"""Pruebas de persistencia, simultaneidad, cuotas y lectura Paper simulada."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi.testclient import TestClient
from app.main import app
from app.shadow.journal import ShadowJournal, JournalError, DAILY_LIMIT, SYMBOL_COOLDOWN, LEASE_SECONDS, flags
from app.shadow.observation import project, failure, ObservationError
from scripts.monitor_shadow import monitor, bounded_int

ROUTE='app.shadow.routes'
START=1767225600  # 2026-01-01 00:00 UTC


def risk_result(symbol='AAPL',category='stock',decision='WAIT',**changes):
    return {'symbol':symbol,'category':category,'decision':decision,'mode':'paper',
            'order_execution_enabled':False,'live_trading_enabled':False,
            'risk_validated':False,'backtest_validated':False,'reasons':['test_reason'],
            'strategy_hypothesis':'WAIT','last_bar_date':'2026-01-01','illustrative_plan':None,
            **changes}


def candidate(**changes):
    plan={'reference_close_usd':'100','notional_cap_usd':'60','risk_budget_usd':'3',
          'estimated_loss_at_reference_distance_usd':'2.40','live_price_verified':False,
          'asset_tradability_verified':False,'fractionability_verified':False,'stop_order_created':False,
          'quantity':'secret-not-projected'}
    return risk_result(decision='LIMITS_PASS_SIMULATION',strategy_hypothesis='BULLISH',
                       illustrative_plan=plan,**changes)


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'journal.sqlite3'
        self.clock=START
        self.j=ShadowJournal(self.path,clock=lambda:self.clock)

    def reserve(self,symbol='AAPL',paused=False):
        return self.j.reserve(symbol,'stock','manual',paused)

    def completed(self,symbol='AAPL',paused=False):
        event,fresh=self.reserve(symbol,paused)
        self.assertTrue(fresh)
        return self.j.finish(event['id'],'WAIT',failure('test_reason'))

    def test_record_roundtrip_and_restart(self):
        item=self.completed()
        second=ShadowJournal(self.path,clock=lambda:self.clock)
        history=second.events()
        self.assertEqual(history['events'][0],item)
        old,fresh=second.reserve('AAPL','stock','manual',False)
        self.assertFalse(fresh)
        self.assertEqual(old['id'],item['id'])
        self.assertEqual(second.stats()['daily_used'],1)

    def test_running_blocks_all_symbols(self):
        self.reserve()
        for symbol in ('AAPL','SPY'):
            with self.subTest(symbol=symbol),self.assertRaises(JournalError) as e:
                self.reserve(symbol)
            self.assertEqual(e.exception.reason,'evaluation_in_progress')

    def test_concurrent_reservation_single_winner(self):
        def attempt(_):
            worker=ShadowJournal(self.path,clock=lambda:self.clock)
            try:
                _,fresh=worker.reserve('AAPL','stock','manual',False)
                return 'reserved' if fresh else 'reused'
            except JournalError as exc:
                return exc.reason
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies=list(pool.map(attempt,range(4)))
        self.assertEqual(replies.count('reserved'),1)
        self.assertEqual(replies.count('evaluation_in_progress'),3)

    def test_symbol_cooldown_persistent(self):
        first=self.completed()
        self.clock+=SYMBOL_COOLDOWN-1
        event,fresh=self.reserve()
        self.assertFalse(fresh)
        self.assertEqual(event['id'],first['id'])
        self.clock+=1
        event,fresh=self.reserve()
        self.assertTrue(fresh)
        self.assertNotEqual(event['id'],first['id'])

    def test_global_cooldown(self):
        self.completed()
        self.clock+=59
        with self.assertRaises(JournalError) as e:
            self.reserve('MSFT')
        self.assertEqual(e.exception.status,429)
        self.clock+=1
        self.assertTrue(self.reserve('MSFT')[1])

    def test_daily_limit_survives_restart_and_resets_utc(self):
        for i in range(DAILY_LIMIT):
            self.clock=START+i*SYMBOL_COOLDOWN
            self.completed()
        self.clock+=SYMBOL_COOLDOWN
        other=ShadowJournal(self.path,clock=lambda:self.clock)
        self.assertEqual(other.stats()['daily_remaining'],0)
        with self.assertRaises(JournalError) as e:
            other.reserve('MSFT','stock','manual',False)
        self.assertEqual(e.exception.reason,'shadow_daily_limit')
        self.clock=START+86400
        self.assertEqual(other.stats()['daily_used'],0)
        self.assertTrue(other.reserve('MSFT','stock','manual',False)[1])

    def test_expired_reservation_recovered_not_overwritten(self):
        event,_=self.reserve()
        self.clock+=LEASE_SECONDS
        history=self.j.events()['events'][0]
        self.assertEqual(history['state'],'ABANDONED')
        self.assertEqual(history['decision'],'BLOCKED')
        late=self.j.finish(event['id'],'WAIT',failure('would_overwrite'))
        self.assertEqual(late['state'],'ABANDONED')
        self.assertEqual(late['observation']['reason_codes'],['evaluation_lease_expired'])
        self.assertFalse(self.reserve()[1])
        self.assertTrue(self.reserve('MSFT')[1])

    def test_finish_twice_cannot_overwrite(self):
        event=self.completed()
        again=self.j.finish(event['id'],'BLOCKED',failure('would_overwrite'),True)
        self.assertEqual(event,again)

    def test_failed_record_is_not_retried_within_cooldown(self):
        event,_=self.reserve()
        failed=self.j.finish(event['id'],'BLOCKED',failure('risk_evaluation_failed'),True)
        self.assertEqual(failed['state'],'FAILED')
        self.assertFalse(self.reserve()[1])

    def test_paginated_and_filtered_history(self):
        a=self.completed()
        self.clock+=SYMBOL_COOLDOWN
        b=self.completed('MSFT')
        page=self.j.events(limit=1)
        self.assertEqual(page['events'][0]['id'],b['id'])
        self.assertEqual(page['next_before_id'],b['id'])
        self.assertEqual(self.j.events(before_id=b['id'])['events'][0]['id'],a['id'])
        self.assertEqual(self.j.events(symbol='MSFT')['count'],1)

    def test_clock_regression_fails_closed(self):
        self.completed()
        self.clock-=1
        with self.assertRaises(JournalError) as e:
            self.reserve('MSFT')
        self.assertEqual(e.exception.reason,'local_clock_regression')

    def test_pause_state_not_reused_from_unpaused(self):
        first=self.completed()
        self.clock+=60
        second,fresh=self.reserve(paused=True)
        self.assertTrue(fresh)
        self.assertNotEqual(first['id'],second['id'])

    def test_stats_no_provider_and_counts(self):
        self.completed()
        self.clock+=SYMBOL_COOLDOWN
        event,_=self.reserve('MSFT')
        self.j.finish(event['id'],'BLOCKED',failure('test_error'),True)
        stats=self.j.stats()
        self.assertEqual(stats['daily_used'],2)
        self.assertEqual(stats['states_today'],{'FAILED':1,'RECORDED':1})
        self.assertEqual(stats['decisions_today'],{'BLOCKED':1,'WAIT':1})


class ProjectionTests(unittest.TestCase):
    def test_entry_is_observation_only_and_whitelisted(self):
        result,payload=project('AAPL','stock',candidate())
        self.assertEqual(result,'LIMITS_PASS_SIMULATION')
        self.assertEqual(payload['shadow_action'],'ENTRY_CANDIDATE_REVIEW_ONLY')
        self.assertEqual(payload['reference_estimate']['notional_cap_usd'],'60')
        self.assertNotIn('quantity',payload['reference_estimate'])

    def test_invalid_mode_symbol_flags(self):
        for changes in ({'mode':'live'},{'symbol':'MSFT'},{'live_trading_enabled':True},
                        {'order_execution_enabled':True},{'risk_validated':None}):
            with self.subTest(changes=changes),self.assertRaises(ObservationError):
                project('AAPL','stock',{**risk_result(),**changes})

    def test_missing_plan_invalid(self):
        data=candidate()
        data['illustrative_plan']=None
        with self.assertRaises(ObservationError):
            project('AAPL','stock',data)

    def test_entry_limits_and_unsafe_plan_rejected(self):
        for changed in ({'notional_cap_usd':'61'},{'risk_budget_usd':'4'},
                        {'estimated_loss_at_reference_distance_usd':'3.1'},{'notional_cap_usd':'NaN'},
                        {'stop_order_created':True}):
            data=candidate()
            data['illustrative_plan'].update(changed)
            with self.subTest(changed=changed),self.assertRaises(ObservationError):
                project('AAPL','stock',data)

    def test_exit_review_only(self):
        data=risk_result(decision='REVIEW_EXIT',strategy_hypothesis='BEARISH')
        decision,obs=project('AAPL','stock',data)
        self.assertEqual(obs['shadow_action'],'EXIT_REVIEW_ONLY')
        self.assertIsNone(obs['reference_estimate'])

    def test_provider_code_allowlist_and_no_raw_secrets(self):
        result=risk_result(decision='BLOCKED',strategy_hypothesis=None,
            risk_status={'provider_http_status':429,'secret':'never'})
        _,obs=project('AAPL','stock',result)
        self.assertEqual(obs['paper_provider_http_status'],429)
        self.assertNotIn('secret',str(obs))


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock=START
        self.j=ShadowJournal(Path(self.temp.name)/'shadow.sqlite3',clock=lambda:self.clock)
        for target,kwargs,name in [
            (ROUTE+'.journal',{'new':self.j},'store'),
            (ROUTE+'.get_preview',{'return_value':risk_result()},'preview'),
            (ROUTE+'.scanner.scanner.snapshot',{'return_value':{'selected':[]}},'snapshot'),
        ]:
            p=patch(target,**kwargs)
            setattr(self,name,p.start())
            self.addCleanup(p.stop)
        p=patch.dict('os.environ',{'TRADEPILOT_RISK_PAUSED':'false'})
        p.start()
        self.addCleanup(p.stop)
        self.client=TestClient(app)

    def test_evaluate_persistent_reuse_no_provider_twice(self):
        first=self.client.post('/shadow/evaluate?symbol=aapl').json()
        self.assertTrue(first['evaluated_now'])
        self.assertFalse(first['submitted_to_broker'])
        self.assertFalse(first['observation_is_order_authorization'])
        second=self.client.post('/shadow/evaluate?symbol=AAPL').json()
        self.assertTrue(second['reused_historical_observation'])
        self.assertFalse(second['evaluated_now'])
        self.assertEqual(first['event']['id'],second['event']['id'])
        self.preview.assert_called_once_with(symbol='AAPL')
        self.assertEqual(self.client.get('/shadow/events').json()['count'],1)

    def test_dynamic_skips_unsupported_and_selects_first_equity(self):
        self.snapshot.return_value={'selected':[{'symbol':'BTC/USD'},{'symbol':'MSFT'}]}
        self.preview.return_value=risk_result('MSFT')
        data=self.client.post('/shadow/evaluate').json()
        self.assertEqual(data['event']['symbol'],'MSFT')
        self.assertEqual(data['event']['selection'],'scanner')

    def test_missing_dynamic_candidates_no_calls(self):
        self.assertEqual(self.client.post('/shadow/evaluate').status_code,409)
        self.preview.assert_not_called()
        self.assertEqual(self.j.stats()['daily_used'],0)

    def test_bad_symbols_no_calls(self):
        for symbol in ('BTC/USD','UNKNOWN','EUR/USD'):
            res=self.client.post('/shadow/evaluate',params={'symbol':symbol})
            self.assertEqual(res.status_code,400)
        self.preview.assert_not_called()

    def test_paused_observation_without_preview(self):
        with patch.dict('os.environ',{'TRADEPILOT_RISK_PAUSED':'true'}):
            out=self.client.post('/shadow/evaluate?symbol=AAPL').json()
            self.assertEqual(out['event']['decision'],'BLOCKED')
            self.assertEqual(out['event']['observation']['reason_codes'],['manual_pause'])
            self.assertTrue(out['paused_now'])
            self.assertTrue(out['recorded_now'])
            self.assertFalse(out['evaluated_now'])
            self.preview.assert_not_called()

    def test_failed_preview_redacts_exception(self):
        self.preview.side_effect=RuntimeError('test-secret')
        out=self.client.post('/shadow/evaluate?symbol=AAPL').json()
        self.assertEqual(out['event']['state'],'FAILED')
        self.assertNotIn('test-secret',str(out))
        self.assertEqual(out['event']['observation']['reason_codes'],['risk_evaluation_failed'])

    def test_invalid_result_fails_closed(self):
        self.preview.return_value=risk_result(order_execution_enabled=True)
        out=self.client.post('/shadow/evaluate?symbol=AAPL').json()
        self.assertEqual(out['event']['decision'],'BLOCKED')
        self.assertEqual(out['event']['state'],'FAILED')

    def test_storage_failure_prevents_evaluation(self):
        with patch.object(self.j,'reserve',side_effect=sqlite3.OperationalError('private')):
            res=self.client.post('/shadow/evaluate?symbol=AAPL')
        self.assertEqual(res.status_code,503)
        self.assertNotIn('private',res.text)
        self.preview.assert_not_called()

    def test_read_routes_no_provider(self):
        self.assertEqual(self.client.get('/shadow/status').status_code,200)
        self.assertEqual(self.client.get('/shadow/events').json()['count'],0)
        self.preview.assert_not_called()

    def test_endpoints_do_not_accept_order_paths(self):
        self.assertEqual(self.client.get('/shadow/evaluate?symbol=AAPL').status_code,405)
        self.assertEqual(self.client.post('/shadow/orders',json={'symbol':'AAPL'}).status_code,404)
        self.assertEqual(self.client.get('/shadow/events?limit=101').status_code,422)


class PaperIntegrationTests(unittest.TestCase):
    def test_market_closed_four_read_only_calls_and_audit(self):
        now=datetime.now(timezone.utc)
        account={'status':'ACTIVE','currency':'USD','cash':'300','equity':'300','last_equity':'300',
            'buying_power':'300','long_market_value':'0','short_market_value':'0',
            'account_blocked':False,'trading_blocked':False,'trade_suspended_by_user':False}
        clock={'timestamp':now.isoformat(),'is_open':False,
               'next_open':(now+timedelta(hours=1)).isoformat(),'next_close':(now+timedelta(hours=7)).isoformat()}
        replies={'account':account,'clock':clock,'positions':[],'orders':[]}
        def get(url,**kwargs):
            base='https://paper-api.alpaca.markets/v2/'
            self.assertTrue(url.startswith(base))
            self.assertFalse(kwargs['follow_redirects'])
            return httpx.Response(200,json=replies[url[len(base):]],request=httpx.Request('GET',url))
        with TemporaryDirectory() as tmp:
            j=ShadowJournal(Path(tmp)/'local.sqlite3')
            with (patch(ROUTE+'.journal',j),
                  patch.dict('os.environ',{'ALPACA_PAPER_KEY_ID':'mock','ALPACA_PAPER_SECRET_KEY':'mock','TRADEPILOT_RISK_PAUSED':'false'}),
                  patch.object(httpx,'get',side_effect=get) as mock_get,patch.object(httpx,'post') as mock_post):
                c=TestClient(app)
                res=c.post('/shadow/evaluate?symbol=AAPL')
                self.assertEqual(res.status_code,200,res.text)
                self.assertEqual(res.json()['event']['observation']['reason_codes'],['market_closed'])
                self.assertEqual(c.post('/shadow/evaluate?symbol=AAPL').status_code,200)
                self.assertEqual(mock_get.call_count,4)
                mock_post.assert_not_called()


class MonitorTests(unittest.TestCase):
    def test_bounded_cycles_and_no_real_sleep(self):
        client=Mock()
        client.post.return_value=Mock(status_code=200)
        client.post.return_value.json.return_value={
            **flags(),'observation_is_order_authorization':False,'reused_historical_observation':False,
            'event':{'id':1,'symbol':'AAPL','finished_at_utc':'test','state':'RECORDED',
                     'decision':'WAIT','observation':{'reason_codes':['test_reason']}}}
        sleeps=Mock()
        out=Mock()
        self.assertEqual(monitor(client,'AAPL',2,15,sleeps,out),0)
        self.assertEqual(client.post.call_count,2)
        sleeps.assert_called_once_with(900)
        self.assertEqual(client.post.call_args.kwargs['params'],{'symbol':'AAPL'})

    def test_monitor_stops_on_quota(self):
        client=Mock()
        client.post.return_value=Mock(status_code=429)
        client.post.return_value.json.return_value={'detail':'shadow_daily_limit'}
        sleep=Mock()
        self.assertEqual(monitor(client,None,3,15,sleep,Mock()),1)
        client.post.assert_called_once()
        sleep.assert_not_called()

    def test_monitor_stops_on_provider_error_recorded(self):
        client=Mock()
        client.post.return_value=Mock(status_code=200)
        client.post.return_value.json.return_value={
            **flags(),'observation_is_order_authorization':False,'reused_historical_observation':False,
            'event':{'id':1,'symbol':'AAPL','finished_at_utc':'test','state':'RECORDED',
                     'decision':'BLOCKED','observation':{'reason_codes':['paper_broker_unavailable']}}}
        sleep=Mock()
        self.assertEqual(monitor(client,'AAPL',3,15,sleep,Mock()),1)
        sleep.assert_not_called()
        client.post.assert_called_once()

    def test_monitor_stops_if_response_unsafe(self):
        client=Mock()
        client.post.return_value=Mock(status_code=200)
        client.post.return_value.json.return_value={'live_trading_enabled':True}
        self.assertEqual(monitor(client,'AAPL',2,15,Mock(),Mock()),1)

    def test_arg_limits(self):
        self.assertEqual(bounded_int(1,24)('24'),24)
        for v in ('0','25','a'):
            with self.assertRaises(Exception):
                bounded_int(1,24)(v)


if __name__=='__main__':
    unittest.main()
