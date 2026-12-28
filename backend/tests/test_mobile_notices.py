"""Notices read-only, temporary SQLite, fake broker and no external requests."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,mock
from fastapi.testclient import TestClient
from app.mobile_dashboard.service import DashboardService
from app.mobile_notifications.service import NoticeService
from app.mobile_notifications.server import create_app
from app.paper_proposals.store import ProposalStore
from app.paper_performance.history import account_projection,project_history
from app.risk.policy import policy
from scripts.demo_mobile_notices import AT,pending_proposal,run_demo
from scripts.demo_paper_tracking import fixture,advance
from scripts.demo_paper_performance import example_account,example_history

class TestMobileNotices(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'journal.sqlite3'
        self.clock=AT
        self.paused=False
        self.service=NoticeService(self.path,clock=lambda:self.clock,pause_fn=lambda:self.paused)
        dashboard=DashboardService(self.path,clock=lambda:self.clock,
                                   policy_fn=lambda:{**policy(),'paused':self.paused})
        self.client=TestClient(create_app(dashboard,self.service),base_url='http://127.0.0.1')
        self.addCleanup(self.client.close)

    def get(self):
        r=self.client.get('/mobile/v1/notices')
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def order(self):
        return next(item for item in self.get()['items'] if item['kind']=='order')

    def test_empty(self):
        r=self.get()
        self.assertEqual(r['items'],[])
        self.assertTrue(r['mobile_read_only'])
        self.assertFalse(r['delivery_guaranteed'])
        self.assertEqual(r['count'],0)

    def test_pending_proposal(self):
        pending_proposal(self.path,lambda:self.clock)
        n=self.get()['items'][0]
        self.assertEqual(n['state'],'PENDING_REVIEW')
        self.assertTrue(n['notify_eligible'])
        self.assertIn('No es una orden',n['message'])
        self.assertFalse(n['authorization'])

    def test_exit(self):
        pending_proposal(self.path,lambda:self.clock,entry=False)
        n=self.get()['items'][0]
        self.assertEqual(n['direction'],'EXIT_REVIEW')
        self.assertIn('Salida',n['message'])

    def test_repeat_stable(self):
        pending_proposal(self.path,lambda:self.clock)
        first=self.get()['items'][0]
        self.clock+=timedelta(seconds=30)
        self.assertEqual(first['key'],self.get()['items'][0]['key'])

    def test_expired_no_mutation(self):
        p=pending_proposal(self.path,lambda:self.clock)
        self.clock+=timedelta(minutes=6)
        n=self.get()['items'][0]
        self.assertEqual(n['state'],'EXPIRED')
        self.assertFalse(n['notify_eligible'])
        with self.service.store._connect() as db:
            row=db.execute('SELECT state FROM paper_proposals WHERE id=?',(p['id'],)).fetchone()
            self.assertEqual(row['state'],'PENDING_REVIEW')

    def test_pause_no_notice(self):
        pending_proposal(self.path,lambda:self.clock)
        self.paused=True
        n=self.get()['items'][0]
        self.assertEqual(n['state'],'CANCELED_PAUSE')
        self.assertFalse(n['notify_eligible'])

    def test_acknowledged_no_notice(self):
        p=pending_proposal(self.path,lambda:self.clock)
        ProposalStore(self.path,clock=lambda:self.clock.timestamp()).review(p['id'],'acknowledge',False)
        n=self.get()['items'][0]
        self.assertEqual(n['state'],'ACKNOWLEDGED')
        self.assertFalse(n['notify_eligible'])

    def test_order_observed_not_filled(self):
        fixture(self.path)
        n=self.order()
        self.assertEqual(n['state'],'OPEN')
        self.assertIn('aún abierta',n['title'])
        self.assertFalse(n['authorization'])

    def test_uncertain_order(self):
        fixture(self.path,uncertain=True)
        n=self.order()
        self.assertEqual(n['state'],'PENDING_RECONCILIATION')
        self.assertIn('no confirma ejecución',n['title'])

    def test_partial_and_terminal(self):
        tracker,_,broker,ident,clock=fixture(self.path)
        before=self.order()
        advance(broker,clock,status='partially_filled',filled_qty='0.2',filled_avg_price='100')
        tracker.sync(ident)
        self.clock=clock[0]
        partial=self.order()
        self.assertEqual(partial['state'],'PARTIAL_OPEN')
        self.assertNotEqual(partial['key'],before['key'])
        tracker.sync(ident)
        self.assertEqual(self.order()['key'],partial['key'])
        advance(broker,clock,status='filled',filled_qty=broker.observed['qty'],filled_avg_price='100.05')
        tracker.sync(ident)
        self.clock=clock[0]
        final=self.order()
        self.assertEqual(final['state'],'COMPLETE')
        self.assertNotEqual(final['key'],partial['key'])

    def test_tracking_error_stable(self):
        tracker,_,broker,ident,clock=fixture(self.path,uncertain=True)
        broker.observed=None
        tracker.sync(ident)
        n=self.order()
        self.assertIn('incierto',n['title'])
        tracker.sync(ident)
        self.assertEqual(n['key'],self.order()['key'])

    def test_order_stale(self):
        fixture(self.path)
        self.clock+=timedelta(minutes=11)
        self.assertFalse(self.order()['notify_eligible'])

    def test_conflicting_account_hides_orders(self):
        tracker,_,broker,ident,clock=fixture(self.path)
        # Simulate an inconsistent local diary, without connecting to any account.
        self.clock+=timedelta(seconds=1)
        with self.service.store._connect() as db:
            db.execute('INSERT INTO paper_performance_snapshots(account_fingerprint,captured_at,account_json,history_json) VALUES(?,?,?,?)',
                ('a'*64,int(self.clock.timestamp()),'{}','{}'))
        r=self.get()
        self.assertFalse(r['account_binding_consistent'])
        self.assertTrue(all(n['kind']!='order' and not n['notify_eligible'] for n in r['items']))

    def test_no_secrets(self):
        fixture(self.path)
        r=self.get()
        self.assertNotIn('account_fingerprint',str(r))
        self.assertNotIn('client_order_id',str(r))
        self.assertNotIn('dedup_key',str(r))
        self.assertNotIn('broker_order_id',str(r))

    def test_no_network(self):
        pending_proposal(self.path,lambda:self.clock)
        with mock.patch('httpx.get',side_effect=AssertionError('network')),mock.patch('httpx.post',side_effect=AssertionError('network')):
            self.assertFalse(self.get()['provider_network_used'])

    def test_http_read_only(self):
        for method in ('POST','PUT','PATCH','DELETE'):
            self.assertEqual(self.client.request(method,'/mobile/v1/notices').status_code,405)
        self.assertEqual(self.client.get('/paper/proposals').status_code,404)

    def test_dashboard_preserved(self):
        self.assertEqual(self.client.get('/health').status_code,200)
        self.assertEqual(self.client.get('/mobile/v1/dashboard').status_code,200)
        self.assertEqual(self.client.get('/docs').status_code,404)

    def test_no_cache_and_host_validation(self):
        self.assertEqual(self.client.get('/mobile/v1/notices').headers['cache-control'],'no-store')
        self.assertEqual(self.client.get('/mobile/v1/notices',headers={'host':'other.example'}).status_code,400)

    def test_failure_sanitized(self):
        with mock.patch.object(self.service,'status',side_effect=ValueError('private path')):
            r=self.client.get('/mobile/v1/notices')
            self.assertEqual(r.status_code,503)
            self.assertEqual(r.json()['detail'],'mobile_notice_data_unavailable')

    def test_demo(self):
        r=run_demo()
        self.assertEqual(r['actual_orders_sent'],0)
        self.assertTrue(r['partial_key_stable'])
        self.assertTrue(r['complete_key_changed'])
