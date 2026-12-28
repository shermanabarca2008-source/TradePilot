"""Conciliación y monitoreo aislados: ninguna prueba usa credenciales ni red real."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest
from unittest.mock import Mock,patch
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi.testclient import TestClient
from app.main import app
from app.market_data.request_guard import RequestGuard,QuotaExceeded
from app.paper_preflight.client import ReadError,PAPER
from app.paper_submission.model import SubmissionError
from app.paper_submission.store import SubmissionStore
from app.paper_submission.client import fingerprint
from app.paper_tracking.model import validate_observation,progress,aggregate
from app.paper_tracking.client import TrackingReadClient
from app.paper_tracking.store import TrackingStore
from app.paper_tracking.service import TrackingService
from scripts.demo_paper_tracking import fixture,advance,run_demo,AT
from scripts.track_paper_orders import main

class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'journal.sqlite3'
        self.service,self.reader,self.broker,self.ident,self.clock=fixture(self.path,uncertain=True)

    def sync(self):
        result=self.service.sync(self.ident)
        self.assertIs(result['live_trading_enabled'],False)
        self.assertIs(result['order_execution_enabled'],False)
        self.assertIs(result['broker_read_only'],True)
        # El único POST ficticio es el de la fase 5.3.2 al crear la reserva.
        self.assertEqual(self.broker.calls,1)
        return result

    def partial(self):
        advance(self.broker,self.clock,status='partially_filled',filled_qty='0.2',filled_avg_price='100')
        return self.sync()

    def assert_conflict(self,reason):
        r=self.sync()
        self.assertEqual(r['status'],'CONFLICT',r)
        self.assertEqual(r['event']['reason'],reason)
        self.assertTrue(r['submission']['blocks_new_submissions'])
        return r

class TrackingTests(Fixture):
    def test_recover_unknown_to_observed(self):
        self.assertEqual(self.service.detail(self.ident)['submission']['state'],'UNKNOWN')
        r=self.sync()
        self.assertEqual(r['status'],'OBSERVED')
        self.assertEqual(r['submission']['state'],'OBSERVED')
        self.assertTrue(r['submission']['blocks_new_submissions'])
        self.assertEqual(self.reader.get_count,2)

    def test_not_found_preserves_unknown(self):
        self.broker.observed=None
        r=self.sync()
        self.assertEqual(r['status'],'NOT_FOUND')
        self.assertEqual(r['submission']['state'],'UNKNOWN')
        self.assertTrue(r['submission']['attention_required'])
        self.assertEqual(r['event']['provider_http_status'],404)

    def test_not_found_preserves_partial(self):
        self.partial()
        self.broker.observed=None
        r=self.sync()
        self.assertEqual(r['submission']['metrics']['filled_qty'],'0.2')
        self.assertTrue(r['submission']['blocks_new_submissions'])

    def test_partial_metrics(self):
        r=self.partial()
        m=r['submission']['metrics']
        self.assertEqual(m['lifecycle'],'PARTIAL_OPEN')
        self.assertEqual(m['remaining_qty'],'0.399101')
        self.assertEqual(m['progress_pct'],'33.38')
        self.assertEqual(m['gross_observed_usd'],'20.00')

    def test_same_snapshot_no_double_count(self):
        self.partial()
        r=self.sync()
        self.assertEqual(r['status'],'UNCHANGED')
        self.assertEqual(self.service.status()['observed_gross_buys_usd'],'20.00')
        self.assertEqual(self.service.status()['tracking_event_count'],2)

    def test_full_terminal_releases_existing_gate(self):
        self.partial()
        advance(self.broker,self.clock,status='filled',filled_qty=self.broker.observed['qty'],filled_avg_price='100')
        r=self.sync()
        self.assertFalse(r['submission']['blocks_new_submissions'])
        self.assertEqual(r['submission']['metrics']['lifecycle'],'COMPLETE')
        old=SubmissionStore(self.path,clock=lambda:int(self.clock[0].timestamp()))
        self.assertEqual(old.status()['unresolved'],0)

    def test_partial_canceled_terminal(self):
        self.partial()
        advance(self.broker,self.clock,status='canceled')
        r=self.sync()
        self.assertEqual(r['submission']['metrics']['lifecycle'],'PARTIAL_TERMINAL')
        self.assertEqual(r['submission']['metrics']['gross_observed_usd'],'20.00')
        self.assertFalse(r['submission']['blocks_new_submissions'])

    def test_expired_zero_fill(self):
        advance(self.broker,self.clock,status='expired')
        r=self.sync()
        self.assertEqual(r['submission']['metrics']['lifecycle'],'TERMINAL_NO_FILL')
        self.assertFalse(r['submission']['blocks_new_submissions'])

    def test_replaced_never_releases(self):
        advance(self.broker,self.clock,status='replaced',replaced_by='other-order')
        r=self.sync()
        self.assertEqual(r['submission']['metrics']['lifecycle'],'MANUAL_REVIEW')
        self.assertTrue(r['submission']['blocks_new_submissions'])
        self.assertTrue(r['submission']['attention_required'])

    def test_done_for_day_does_not_release(self):
        advance(self.broker,self.clock,status='done_for_day')
        r=self.sync()
        self.assertTrue(r['submission']['blocks_new_submissions'])

    def test_terminal_skip_network(self):
        advance(self.broker,self.clock,status='canceled')
        self.sync()
        count=self.reader.get_count
        self.assertEqual(self.sync()['status'],'ALREADY_TERMINAL')
        self.assertEqual(self.service.sync()['status'],'NO_PENDING_SUBMISSIONS')
        self.assertEqual(self.reader.get_count,count)

    def test_unknown_broker_status(self):
        advance(self.broker,self.clock,status='unrecognized')
        self.assert_conflict('unknown_broker_status')

    def test_order_mismatch(self):
        advance(self.broker,self.clock,symbol='MSFT')
        self.assert_conflict('broker_order_mismatch')

    def test_missing_asset_class_is_not_verified(self):
        del self.broker.observed['asset_class']
        self.assert_conflict('broker_asset_class_mismatch')

    def test_broker_identity_changed(self):
        self.sync()
        advance(self.broker,self.clock,id='other-identifier')
        self.assert_conflict('broker_order_identity_changed')

    def test_invalid_partial(self):
        advance(self.broker,self.clock,status='partially_filled')
        self.assert_conflict('invalid_partial_fill')

    def test_rejected_with_fill(self):
        advance(self.broker,self.clock,status='rejected',filled_qty='0.1',filled_avg_price='100')
        self.assert_conflict('invalid_unfilled_status')

    def test_fill_regression(self):
        self.partial()
        advance(self.broker,self.clock,status='partially_filled',filled_qty='0.1',filled_avg_price='100')
        r=self.assert_conflict('broker_fill_regressed')
        self.assertEqual(r['submission']['metrics']['filled_qty'],'0.2')

    def test_average_changed_without_quantity(self):
        self.partial()
        advance(self.broker,self.clock,filled_avg_price='100.01')
        self.assert_conflict('fill_average_changed_without_quantity')

    def test_stale_broker_timestamp(self):
        self.partial()
        self.broker.observed['updated_at']=AT.isoformat()
        self.assert_conflict('broker_update_regressed')

    def test_same_timestamp_changed_status(self):
        self.sync()
        self.broker.observed['status']='canceled'
        self.assert_conflict('same_timestamp_conflict')

    def test_future_timestamp(self):
        self.broker.observed['updated_at']=(AT+timedelta(seconds=60)).isoformat()
        self.assert_conflict('broker_timestamps_unverified')

    def test_missing_timestamp(self):
        del self.broker.observed['updated_at']
        self.assert_conflict('broker_timestamps_unverified')

    def test_old_created_timestamp(self):
        self.broker.observed['created_at']=(AT-timedelta(minutes=3)).isoformat()
        self.assert_conflict('broker_timestamps_unverified')

    def test_new_replacement_not_followed(self):
        advance(self.broker,self.clock,replaces='other')
        self.assert_conflict('replacement_requires_manual_review')

    def test_read_error_persists_without_unlock(self):
        self.reader.order_lookup=Mock(side_effect=ReadError('alpaca_read_rejected',429))
        r=self.sync()
        self.assertEqual(r['status'],'READ_ERROR')
        self.assertEqual(r['event']['provider_http_status'],429)
        self.assertTrue(r['submission']['blocks_new_submissions'])
        self.assertEqual(r['submission']['state'],'UNKNOWN')

    def test_wrong_account_no_order_lookup(self):
        self.reader.account_fingerprint=lambda:'b'*64
        self.reader.order_lookup=Mock()
        self.assert_conflict('paper_account_changed')
        self.reader.order_lookup.assert_not_called()

    def test_invalid_fingerprint_no_order_lookup(self):
        self.reader.account_fingerprint=lambda:None
        self.reader.order_lookup=Mock()
        self.assert_conflict('paper_account_identity_unverified')
        self.reader.order_lookup.assert_not_called()

    def test_event_history_and_pagination(self):
        self.sync()
        self.partial()
        self.sync()
        history=self.service.events(self.ident,limit=2)
        self.assertEqual(history['count'],2)
        next_=self.service.events(self.ident,limit=2,before_id=history['next_before_id'])
        self.assertEqual(next_['count'],1)
        self.assertLess(next_['events'][0]['id'],history['events'][-1]['id'])

    def test_durable_restart_no_duplicate_notional(self):
        self.partial()
        self.service.store=TrackingStore(self.path,clock=lambda:int(self.clock[0].timestamp()))
        r=self.sync()
        self.assertEqual(r['status'],'UNCHANGED')
        self.assertEqual(self.service.status()['observed_gross_buys_usd'],'20.00')

    def test_quota_rejection_does_not_read(self):
        self.service.guarded=Mock(side_effect=QuotaExceeded('local'))
        with self.assertRaises(QuotaExceeded):
            self.service.sync()
        self.assertEqual(self.reader.get_count,0)

    def test_empty_journal_skips_quota_and_network(self):
        s=TrackingService(store=TrackingStore(Path(self.temp.name)/'empty.sqlite3'),
                          client_factory=Mock(),guarded=Mock(),budget=lambda:{})
        r=s.sync()
        self.assertEqual(r['status'],'NO_PENDING_SUBMISSIONS')
        self.assertFalse(r['network_used'])
        s.client_factory.assert_not_called()
        s.guarded.assert_not_called()
        self.assertEqual(s.status()['submission_count'],0)

    def test_local_status_no_network(self):
        s=self.service.status()
        self.assertIsNone(s['realized_pnl_usd'])
        self.assertTrue(s['gross_observations_are_not_profit'])
        self.assertEqual(self.reader.get_count,0)

    def test_sell_gross_separate(self):
        s,rd,b,i,c=fixture(Path(self.temp.name)/'sell.sqlite3',sell=True)
        advance(b,c,status='partially_filled',filled_qty='0.2',filled_avg_price='99.9')
        self.assertEqual(s.sync(i)['status'],'OBSERVED')
        summary=s.status()
        self.assertEqual(summary['observed_gross_sells_usd'],'19.98')
        self.assertEqual(summary['observed_gross_buys_usd'],'0.00')
        self.assertIsNone(summary['realized_pnl_usd'])

    def test_concurrent_same_snapshot_keeps_one_fill(self):
        advance(self.broker,self.clock,status='partially_filled',filled_qty='0.2',filled_avg_price='100')
        account=self.reader.account_fingerprint()
        raw=deepcopy(self.broker.observed)
        def record(_):
            s=TrackingStore(self.path,clock=lambda:int(self.clock[0].timestamp()))
            return s.record(self.ident,account,raw,self.clock[0])['status']
        with ThreadPoolExecutor(max_workers=3) as pool:
            outcomes=list(pool.map(record,range(3)))
        self.assertEqual(outcomes.count('OBSERVED'),1)
        self.assertEqual(outcomes.count('UNCHANGED'),2)
        self.assertEqual(self.service.status()['observed_gross_buys_usd'],'20.00')

    def test_atomic_event_and_release_rollback(self):
        self.partial()
        advance(self.broker,self.clock,status='filled',filled_qty=self.broker.observed['qty'],filled_avg_price='100')
        with patch.object(self.service.store,'_record',side_effect=sqlite3.OperationalError('test')):
            with self.assertRaises(sqlite3.OperationalError):
                self.service.sync(self.ident)
        got=self.service.detail(self.ident)['submission']
        self.assertTrue(got['blocks_new_submissions'])
        self.assertEqual(got['metrics']['filled_qty'],'0.2')

    def test_demo_no_real_network(self):
        result=run_demo()
        self.assertFalse(result['network_used'])
        self.assertEqual(result['actual_orders_sent'],0)
        self.assertTrue(result['not_found_preserved_block'])
        self.assertFalse(result['final_order_block'])

    def test_cli_stops_on_terminal_or_empty(self):
        s=Mock()
        s.sync.return_value={'status':'NO_PENDING_SUBMISSIONS'}
        sleep=Mock()
        with patch('scripts.track_paper_orders.output'):
            self.assertEqual(main(['--cycles','4'],service=s,sleep=sleep),0)
        s.sync.assert_called_once()
        sleep.assert_not_called()

    def test_cli_bounded_cycles(self):
        s=Mock()
        s.sync.return_value={'status':'UNCHANGED','submission':{'blocks_new_submissions':True}}
        sleep=Mock()
        with patch('scripts.track_paper_orders.output'):
            self.assertEqual(main(['--cycles','3','--interval','60'],service=s,sleep=sleep),0)
        self.assertEqual(s.sync.call_count,3)
        self.assertEqual(sleep.call_count,2)

    def test_cli_stops_on_uncertain_read(self):
        s=Mock()
        s.sync.return_value={'status':'NOT_FOUND','submission':{'blocks_new_submissions':True}}
        with patch('scripts.track_paper_orders.output'):
            self.assertEqual(main(['--cycles','3'],service=s,sleep=Mock()),2)
        s.sync.assert_called_once()

class RouteTests(Fixture):
    def setUp(self):
        super().setUp()
        p=patch('app.paper_tracking.routes.service',self.service)
        p.start()
        self.addCleanup(p.stop)
        self.http=TestClient(app)
        self.addCleanup(self.http.close)

    def test_status_list_detail_history(self):
        for endpoint in ('status','orders',f'orders/{self.ident}',f'orders/{self.ident}/events'):
            r=self.http.get('/paper/tracking/'+endpoint)
            self.assertEqual(r.status_code,200,r.text)
            self.assertFalse(r.json()['live_trading_enabled'])
        self.assertEqual(self.reader.get_count,0)

    def test_sync_endpoint_safe(self):
        r=self.http.post('/paper/tracking/sync')
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['status'],'OBSERVED')
        self.assertEqual(self.broker.calls,1)

    def test_bad_ids_and_limit(self):
        for path in ('orders/0','orders/9999','orders?limit=101'):
            r=self.http.get('/paper/tracking/'+path)
            self.assertIn(r.status_code,(404,422))

    def test_sync_even_pause_or_market_closed(self):
        # Seguimiento no consulta reloj ni política de pausa.
        with patch.dict('os.environ',{'TRADEPILOT_RISK_PAUSED':'true','TRADEPILOT_PAPER_SUBMISSION_ENABLED':'false'}):
            self.assertEqual(self.http.post('/paper/tracking/sync').status_code,200)
        self.assertEqual(self.reader.get_count,2)

    def test_budget_shared_and_no_extra_reads(self):
        guard=RequestGuard(Path(self.temp.name)/'quota.sqlite3',2,24,clock=lambda:AT.timestamp())
        from app.paper_preflight.routes import guarded
        with patch('app.paper_preflight.routes.guard',guard):
            self.service.guarded=guarded
            for _ in range(2):
                self.assertEqual(self.http.post('/paper/tracking/sync').status_code,200)
            self.assertEqual(self.http.post('/paper/tracking/sync').status_code,429)
        self.assertEqual(self.reader.get_count,4)

class ClientTests(unittest.TestCase):
    def test_fixed_read_hosts_no_post(self):
        account={'id':'aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa','currency':'USD'}
        replies=[httpx.Response(200,json=account,request=httpx.Request('GET',PAPER)),
                 httpx.Response(404,json={},request=httpx.Request('GET',PAPER))]
        with patch.dict('os.environ',{'ALPACA_PAPER_KEY_ID':'fake','ALPACA_PAPER_SECRET_KEY':'fake'}), \
             patch('httpx.get',side_effect=replies) as get,patch('httpx.post') as post:
            client=TrackingReadClient()
            self.assertEqual(client.account_fingerprint(),fingerprint(account))
            self.assertIsNone(client.order_lookup('tp-p-'+'a'*40))
            self.assertEqual(get.call_args_list[0].args[0],PAPER+'/account')
            self.assertEqual(get.call_args_list[1].args[0],PAPER+'/orders:by_client_order_id')
            self.assertFalse(get.call_args_list[1].kwargs['follow_redirects'])
            self.assertFalse(get.call_args_list[1].kwargs['trust_env'])
            post.assert_not_called()

if __name__=='__main__':
    unittest.main()
