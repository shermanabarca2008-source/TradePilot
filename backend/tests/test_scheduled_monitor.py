"""Agenda persistente y orquestación de lectura exclusivamente con datos falsos."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app.mobile_settings.auth import TokenFile
from app.mobile_settings import store as controls
from app.risk.policy import pause
from app.scheduled_monitor import service as svc
from app.scheduled_monitor.store import ScheduleStore, ScheduleError, worker_lock, INTERVAL, DAILY_LIMIT
from app.scheduled_monitor.server import create_app
from scripts.demo_scheduled_monitor import FakeOps, AT, run_demo
from scripts.run_scheduled_monitor import run
from app.market_data.scanner import InvalidHistory
from app.market_data.twelve_data import MarketDataError
from app.brokers.alpaca_paper import PaperBrokerError

class Fixture(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.now=[AT]
        self.clock=lambda:self.now[0]
        self.store=ScheduleStore(self.root/'agenda.sqlite3',self.clock)
        self.ops=FakeOps(self.root/'shadow.sqlite3',self.clock)
        self.paused=False
        self.allowed=True
        self.monitor=self.make()
    def make(self):
        return svc.Monitor(ScheduleStore(self.store.path,self.clock),self.ops,
                           lambda:self.paused,lambda:self.allowed,lambda:None,True)
    def tick(self):
        with worker_lock(self.store.lock_path):
            return self.monitor.tick()

class TestLedger(Fixture):
    def test_initial_status(self):
        s=self.store.status()
        self.assertEqual(s['daily_attempts'],0)
        self.assertTrue(s['due_now'])
        self.assertIsNone(s['last_cycle'])
    def test_reservation_persisted(self):
        r=self.store.reserve()
        reopened=ScheduleStore(self.store.path,self.clock)
        self.assertEqual(reopened.status()['last_cycle']['state'],'RUNNING')
        self.assertEqual(reopened.status()['daily_attempts'],1)
        self.assertEqual(r['id'],1)
    def test_running_cycle_rejects_second_reservation(self):
        self.store.reserve()
        with self.assertRaisesRegex(ScheduleError,'cycle_in_progress'):
            self.store.reserve()
    def test_recovery_does_not_retry(self):
        self.store.reserve()
        with worker_lock(self.store.lock_path):
            self.store.recover()
            self.assertIsNone(self.store.reserve())
        s=self.store.status()
        self.assertEqual(s['last_cycle']['state'],'INTERRUPTED')
        self.assertEqual(s['daily_attempts'],1)
    def test_rotation_survives_recovery(self):
        r=self.store.reserve()
        self.store.set_batch(r['id'],['AAPL','SPY','MSFT'],3)
        with worker_lock(self.store.lock_path):
            self.store.recover()
        self.now[0]+=INTERVAL
        self.assertEqual(self.store.reserve()['cursor'],3)
    def test_no_catch_up(self):
        r=self.store.reserve()
        self.store.finish(r['id'],'NO_CANDIDATE',{})
        self.now[0]+=INTERVAL*5
        r=self.store.reserve()
        self.store.finish(r['id'],'NO_CANDIDATE',{})
        self.assertIsNone(self.store.reserve())
        self.assertEqual(self.store.status()['daily_attempts'],2)
    def test_daily_quota_and_reset(self):
        # 12 intervals fit in the UTC day when starting at midnight.
        self.now[0]=AT//86400*86400
        for _ in range(DAILY_LIMIT):
            r=self.store.reserve()
            self.store.finish(r['id'],'NO_CANDIDATE',{})
            self.now[0]+=INTERVAL
        self.assertIsNone(self.store.reserve())
        self.assertEqual(self.store.status()['daily_remaining'],0)
        self.now[0]=(self.now[0]//86400+1)*86400
        self.assertIsNotNone(self.store.reserve())
        self.assertEqual(self.store.status()['daily_attempts'],1)
    def test_quota_counts_error(self):
        r=self.store.reserve()
        self.store.finish(r['id'],'ERROR',{})
        self.assertEqual(self.store.status()['daily_attempts'],1)
        self.assertIsNone(self.store.reserve())
    def test_clock_regression_fails_closed(self):
        r=self.store.reserve()
        self.store.finish(r['id'],'NO_CANDIDATE',{})
        self.now[0]-=1
        with self.assertRaisesRegex(ScheduleError,'scheduler_clock_regression'):
            self.store.reserve()
    def test_worker_exclusion(self):
        with worker_lock(self.store.lock_path):
            with self.assertRaisesRegex(ScheduleError,'monitor_already_running'):
                with worker_lock(self.store.lock_path):
                    self.fail('second worker admitted')
        with worker_lock(self.store.lock_path):
            pass

class TestMonitor(Fixture):
    def test_paused_no_calls(self):
        self.paused=True
        self.assertEqual(self.tick()['status'],'PAUSED')
        self.assertEqual(self.ops.calls,[])
        self.assertEqual(self.store.status()['daily_attempts'],0)
    def test_submission_enabled_blocks(self):
        self.allowed=False
        self.assertEqual(self.tick()['status'],'SUBMISSION_ENABLED')
        self.assertEqual(self.ops.calls,[])
    def test_status_does_not_call_ops(self):
        result=self.monitor.status()
        self.assertFalse(result['provider_network_used_for_status'])
        self.assertFalse(result['worker_autostart'])
        self.assertEqual(self.ops.calls,[])
    def test_quota_block_no_network_stage(self):
        self.ops.quota=False
        self.assertEqual(self.tick()['status'],'QUOTA_BLOCKED')
        self.assertEqual(self.ops.calls,['budget_local'])
    def test_closed_no_scan(self):
        self.ops.open=False
        r=self.tick()
        self.assertEqual(r['status'],'MARKET_CLOSED')
        self.assertEqual(self.ops.calls,['budget_local','fake_clock'])
        self.assertEqual(r['cycle']['batch'],[])
        self.assertEqual(self.store.status()['cursor'],0)
        self.now[0]+=INTERVAL
        self.assertEqual(self.tick()['status'],'NOT_DUE')
    def test_invalid_clock_blocks(self):
        with mock.patch.object(self.ops,'market_clock',return_value={'is_open':True}):
            self.assertEqual(self.tick()['status'],'ERROR')
        self.assertEqual(self.ops.calls,['budget_local'])
    def test_near_close_blocks(self):
        data=self.ops.market_clock()
        from app.scheduled_monitor.store import iso
        data['next_close']=iso(self.clock()+30)
        self.ops.calls.clear()
        with mock.patch.object(self.ops,'market_clock',return_value=data):
            self.assertEqual(self.tick()['status'],'MARKET_CLOSED')
        self.assertFalse(any('history' in c for c in self.ops.calls))
    def test_pause_after_clock(self):
        original=self.ops.market_clock
        def clock():
            data=original()
            self.paused=True
            return data
        with mock.patch.object(self.ops,'market_clock',side_effect=clock):
            self.assertEqual(self.tick()['status'],'PAUSED')
        self.assertEqual(self.ops.calls,['budget_local','fake_clock'])
    def test_pause_during_scan(self):
        original=self.ops.scan
        def scan(asset,now):
            data=original(asset,now)
            self.paused=True
            return data
        with mock.patch.object(self.ops,'scan',side_effect=scan):
            self.assertEqual(self.tick()['status'],'PAUSED')
        self.assertEqual(len([c for c in self.ops.calls if c.startswith('fake_history:')]),1)
        self.assertNotIn('local_proposal',self.ops.calls)
    def test_invalid_history_skips_asset(self):
        original=self.ops.scan
        def scan(asset,now):
            if asset.symbol=='AAPL':
                raise InvalidHistory('bad')
            return original(asset,now)
        with mock.patch.object(self.ops,'scan',side_effect=scan):
            result=self.tick()
        self.assertEqual(result['status'],'PROPOSAL_CREATED')
        self.assertNotEqual(result['cycle']['result']['symbol'],'AAPL')
    def test_all_history_invalid(self):
        with mock.patch.object(self.ops,'scan',side_effect=InvalidHistory('bad')):
            self.assertEqual(self.tick()['status'],'NO_CANDIDATE')
        self.assertNotIn('local_proposal',self.ops.calls)
    def test_provider_failure_no_retry(self):
        with mock.patch.object(self.ops,'scan',side_effect=MarketDataError('SECRET',429)) as m:
            result=self.tick()
            self.assertEqual(m.call_count,1)
            self.assertEqual(result['status'],'ERROR')
            self.assertNotIn('SECRET',str(result))
        self.assertEqual(self.tick()['status'],'NOT_DUE')
    def test_broker_failure_no_scan(self):
        with mock.patch.object(self.ops,'market_clock',side_effect=PaperBrokerError('SECRET')):
            result=self.tick()
        self.assertEqual(result['status'],'ERROR')
        self.assertNotIn('SECRET',str(result))
        self.assertEqual(self.ops.calls,['budget_local'])
    def test_open_selects_best_and_proposes_only(self):
        r=self.tick()
        self.assertEqual(r['status'],'PROPOSAL_CREATED')
        self.assertEqual(r['cycle']['result']['symbol'],'AAPL')
        self.assertEqual(r['cycle']['batch'],['AAPL','SPY','MSFT'])
        for k in ('submitted_to_broker','execution_authorized','order_execution_enabled','live_trading_enabled'):
            self.assertIs(r[k],False)
        p=self.ops.proposals.get(r['cycle']['result']['proposal_id'],False)
        self.assertEqual(p['state'],'PENDING_REVIEW')
        self.assertFalse(p['execution_authorized'])
    def test_second_process_not_due(self):
        self.tick()
        count=len(self.ops.calls)
        self.assertEqual(self.make().tick()['status'],'NOT_DUE')
        self.assertEqual(len(self.ops.calls),count)
    def test_batch_rotates(self):
        first=self.tick()['cycle']['batch']
        self.now[0]+=INTERVAL
        second=self.tick()['cycle']['batch']
        self.assertTrue(set(first).isdisjoint(second))
        self.assertEqual(self.store.status()['cursor'],6)
    def test_existing_symbol_bar_not_reactivated_after_rotation(self):
        for _ in range(len(svc.UNIVERSE)//3):
            self.assertEqual(self.tick()['status'],'PROPOSAL_CREATED')
            self.now[0]+=INTERVAL
        r=self.tick()
        self.assertEqual(r['status'],'PROPOSAL_ALREADY_EXISTS')
        self.assertEqual(r['cycle']['result']['symbol'],'AAPL')
        p=self.ops.proposals.get(r['cycle']['result']['proposal_id'],False)
        self.assertNotEqual(p['state'],'PENDING_REVIEW')
        self.assertFalse(p['execution_authorized'])
    def test_non_directional_no_proposal(self):
        self.ops.directional=False
        r=self.tick()
        self.assertEqual(r['status'],'NO_PROPOSAL')
        self.assertNotIn('local_proposal',self.ops.calls)
    def test_historical_no_proposal(self):
        original=self.ops.evaluate
        def evaluate(symbol):
            return {**original(symbol),'recorded_now':False,'evaluated_now':False,'reused_historical_observation':True}
        with mock.patch.object(self.ops,'evaluate',side_effect=evaluate):
            self.assertEqual(self.tick()['status'],'NO_PROPOSAL')
        self.assertNotIn('local_proposal',self.ops.calls)
    def test_invalid_envelope_fails_closed(self):
        original=self.ops.evaluate
        def evaluate(symbol):
            return {**original(symbol),'order_execution_enabled':True}
        with mock.patch.object(self.ops,'evaluate',side_effect=evaluate):
            self.assertEqual(self.tick()['status'],'ERROR')
        self.assertNotIn('local_proposal',self.ops.calls)
    def test_pause_after_evaluation_blocks_proposal(self):
        original=self.ops.evaluate
        def evaluate(symbol):
            data=original(symbol)
            self.paused=True
            return data
        with mock.patch.object(self.ops,'evaluate',side_effect=evaluate):
            self.assertEqual(self.tick()['status'],'PAUSED')
        self.assertNotIn('local_proposal',self.ops.calls)
    def test_shadow_conflict(self):
        with mock.patch.object(self.ops,'evaluate',side_effect=HTTPException(429,'quota')):
            self.assertEqual(self.tick()['status'],'SHADOW_BUSY')
    def test_proposal_rejected(self):
        with mock.patch.object(self.ops,'propose',side_effect=HTTPException(409,'expired')):
            self.assertEqual(self.tick()['status'],'PROPOSAL_REJECTED')
    def test_real_pause_gate_missing_db(self):
        m=svc.Monitor(self.store,self.ops,pause,lambda:True,lambda:None)
        with mock.patch.object(controls,'SETTINGS_PATH',self.root/'missing.sqlite3'),mock.patch.dict(
                'os.environ',{'TRADEPILOT_RISK_PAUSED':'false'}):
            self.assertEqual(m.tick()['status'],'PAUSED')
        self.assertEqual(self.ops.calls,[])
    def test_cli_once_locks_and_recovers(self):
        reports=[]
        self.assertEqual(run(self.monitor,output=reports.append),0)
        self.assertEqual(reports[0]['status'],'PROPOSAL_CREATED')
        with worker_lock(self.store.lock_path):
            with self.assertRaises(ScheduleError):
                run(self.monitor,output=reports.append)
    def test_cli_run_stops_on_error(self):
        with mock.patch.object(self.ops,'market_clock',side_effect=PaperBrokerError('bad')):
            sleep=mock.Mock()
            reports=[]
            self.assertEqual(run(self.monitor,True,sleep=sleep,output=reports.append),1)
            sleep.assert_not_called()
        self.assertEqual(reports[0]['status'],'ERROR')

class TestAdapter(Fixture):
    def test_market_clock_stale(self):
        data=self.ops.market_clock()
        with self.assertRaises(ScheduleError):
            svc.market_session(data,self.clock()+120)
    def test_market_clock_missing_offset(self):
        data=self.ops.market_clock()
        data['timestamp']='2026-12-28T15:00:00'
        with self.assertRaises(ScheduleError):
            svc.market_session(data,self.clock())
    def test_shared_quota_check(self):
        with mock.patch.object(svc,'get_local_usage',return_value={'minute_used':3,'minute_limit':6,'daily_used':0,'daily_limit':700}),mock.patch.object(
                svc,'local_usage',return_value={'minute_used':0,'minute_limit':4,'daily_used':0,'daily_limit':40}),mock.patch.object(
                svc.shadow.journal,'stats',return_value={'daily_remaining':24}):
            self.assertFalse(svc.ProviderOps().budget())
    def test_news_quota_blocks_new_cycle(self):
        with mock.patch.object(svc,'get_local_usage',return_value={'minute_used':0,'minute_limit':6,'daily_used':0,'daily_limit':700}),mock.patch.object(
                svc,'local_usage',return_value={'minute_used':0,'minute_limit':4,'daily_used':40,'daily_limit':40}),mock.patch.object(
                svc.shadow.journal,'stats',return_value={'daily_remaining':24}):
            self.assertFalse(svc.ProviderOps().budget())
    def test_scanner_uses_strategy_cache_key(self):
        asset=svc.UNIVERSE[0]
        with mock.patch.object(svc,'TwelveDataClient') as td,mock.patch.object(svc,'analyze',return_value={'ok':True}) as analyze:
            self.assertEqual(svc.ProviderOps().scan(asset,self.clock()),{'ok':True})
            td.return_value.get_history.assert_called_once_with(asset.symbol,'1day',200)
            analyze.assert_called_once()

class TestGateway(Fixture):
    def test_auth_and_preserved_routes(self):
        token=TokenFile(self.root/'token.key')
        secret=token.create()
        app=create_app(token_file=token,gate=lambda:None,monitor=self.monitor)
        client=TestClient(app,base_url='http://127.0.0.1')
        path='/mobile/v1/monitor/status'
        self.assertEqual(client.get(path).status_code,401)
        headers={'Authorization':'Bearer '+secret}
        self.assertEqual(client.get(path,headers={**headers,'Origin':'http://localhost'}).status_code,403)
        r=client.get(path,headers=headers)
        self.assertEqual(r.status_code,200)
        self.assertFalse(r.json()['order_execution_enabled'])
        self.assertEqual(self.ops.calls,[])
        self.assertEqual(client.post(path,headers=headers).status_code,405)
        paths={r.path for r in app.routes}
        self.assertTrue({'/health','/mobile/v1/dashboard','/mobile/v1/notices','/mobile/v1/settings',
                         '/mobile/v1/reviews',path}<=paths)
    def test_demo_does_not_use_provider(self):
        r=run_demo()
        self.assertEqual(r['calls_while_paused'],0)
        self.assertEqual(r['actual_orders_sent'],0)
        self.assertFalse(r['provider_network_used'])
        self.assertEqual(r['restart']['status'],'NOT_DUE')
        self.assertEqual(r['closed']['status'],'MARKET_CLOSED')
