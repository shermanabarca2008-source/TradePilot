"""Contrato del servidor móvil; SQLite temporal, sin APIs ni órdenes reales."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,mock
from fastapi.testclient import TestClient
from app.mobile_dashboard.server import create_app
from app.mobile_dashboard.service import DashboardService,account_view
from app.paper_performance.history import account_projection,project_history
from app.risk.policy import policy
from scripts.demo_paper_performance import AT,example_account,example_history
from scripts.demo_paper_tracking import fixture,advance

class TestMobileDashboard(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'demo.sqlite3'
        self.clock=AT
        self.paused=False
        self.service=DashboardService(self.path,clock=lambda:self.clock,
                         policy_fn=lambda:{**policy(),'paused':self.paused})
        self.client=TestClient(create_app(self.service),base_url='http://127.0.0.1')
        self.addCleanup(self.client.close)

    def get(self):
        result=self.client.get('/mobile/v1/dashboard')
        self.assertEqual(result.status_code,200,result.text)
        return result.json()

    def seed(self,account=None,history=None):
        fp,raw=account_projection(example_account() if account is None else account)
        hist=project_history(example_history() if history is None else history,self.clock)
        return self.service.performance.save(fp,raw,hist)

    def test_health_only(self):
        r=self.client.get('/health')
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()['service'],'tradepilot_mobile')
        self.assertFalse(self.path.exists())

    def test_empty(self):
        j=self.get()
        self.assertEqual(j['mode'],'paper')
        self.assertTrue(j['mobile_read_only'])
        self.assertIsNone(j['snapshot']['account'])
        self.assertIsNone(j['history'])
        self.assertIsNone(j['local_fifo']['matched_gross_pnl_usd'])
        self.assertEqual(j['proposal_page']['count'],0)
        self.assertEqual(j['order_page']['count'],0)

    def test_saved_account(self):
        snapshot=self.seed()
        j=self.get()
        self.assertEqual(j['snapshot']['id'],snapshot['snapshot_id'])
        self.assertEqual(j['snapshot']['account']['equity_usd'],'315')
        self.assertEqual(j['history']['point_count'],4)
        self.assertEqual(j['history']['raw_sampled_equity_drawdown_pct'],'2.5806')

    def test_no_provider_calls(self):
        self.seed()
        with mock.patch('httpx.get',side_effect=AssertionError('Unexpected provider GET')), \
             mock.patch('httpx.post',side_effect=AssertionError('Unexpected provider POST')):
            self.assertFalse(self.get()['provider_network_used'])

    def test_stale(self):
        self.seed()
        self.clock+=timedelta(minutes=16)
        self.assertTrue(self.get()['snapshot']['stale'])

    def test_history_gap_retained(self):
        h=example_history()
        h['equity'][1]=None
        self.seed(history=h)
        j=self.get()['history']
        self.assertEqual(j['missing_equity_points'],1)
        self.assertIsNone(j['points'][1]['equity_usd'])

    def test_latest_snapshot(self):
        first=self.seed()
        second=self.seed()
        j=self.get()
        self.assertNotEqual(first['snapshot_id'],second['snapshot_id'])
        self.assertEqual(j['snapshot']['id'],second['snapshot_id'])
        self.assertTrue(j['history_consistent'])

    def test_pause_policy(self):
        self.paused=True
        self.assertTrue(self.get()['risk_policy']['paused'])

    def test_flags_never_authorize_execution(self):
        j=self.get()
        for flag in ('order_execution_enabled','live_trading_enabled',
                     'profitability_validated','push_notification_sent'):
            self.assertIs(j[flag],False)

    def test_projection_does_not_expose_identity(self):
        self.seed()
        j=self.get()
        text=str(j)
        self.assertNotIn(example_account()['id'],text)
        self.assertNotIn('account_fingerprint',text)
        self.assertNotIn('client_order_id',text)

    def test_existing_proposal_and_order(self):
        tracker,_,broker,ident,clock=fixture(self.path)
        j=self.get()
        self.assertEqual(j['proposal_page']['count'],1)
        self.assertEqual(j['order_page']['count'],1)
        self.assertEqual(j['order_page']['items'][0]['symbol'],'AAPL')
        self.assertTrue(j['order_page']['items'][0]['blocks_new_submissions'])
        self.assertNotIn('client_order_id',str(j))
        self.assertNotIn('dedup_key',str(j))

    def test_terminal_fill(self):
        tracker,_,broker,ident,clock=fixture(self.path)
        advance(broker,clock,status='filled',filled_qty=broker.observed['qty'],filled_avg_price='100')
        tracker.sync(ident)
        j=self.get()
        self.assertEqual(j['order_page']['items'][0]['lifecycle'],'COMPLETE')
        self.assertFalse(j['order_page']['items'][0]['blocks_new_submissions'])
        self.assertIsNone(j['local_fifo']['matched_gross_pnl_usd'])

    def test_conflict(self):
        self.seed()
        fixture(self.path)
        j=self.get()
        self.assertFalse(j['account_binding_consistent'])
        self.assertIsNone(j['snapshot']['account'])
        self.assertIsNone(j['history'])
        self.assertIsNone(j['local_fifo'])
        self.assertEqual(j['order_page']['items'],[])

    def test_matching_account(self):
        tracker,_,broker,ident,clock=fixture(self.path)
        self.seed(account=broker.account_raw())
        j=self.get()
        self.assertTrue(j['account_binding_consistent'])
        self.assertEqual(j['order_page']['count'],1)

    def test_no_write_routes(self):
        for path in ('/mobile/v1/dashboard','/health'):
            for method in ('POST','PUT','PATCH','DELETE'):
                with self.subTest(path=path,method=method):
                    self.assertEqual(self.client.request(method,path).status_code,405)

    def test_no_original_backend_routes(self):
        for path in ('/paper/performance/refresh','/paper/proposals','/broker/paper/account',
                     '/paper/tracking/sync','/config','/docs','/redoc','/openapi.json'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code,404)

    def test_no_cache(self):
        r=self.client.get('/mobile/v1/dashboard')
        self.assertEqual(r.headers['cache-control'],'no-store')
        self.assertEqual(r.headers['x-content-type-options'],'nosniff')

    def test_untrusted_host(self):
        self.assertEqual(self.client.get('/health',headers={'host':'foreign.example'}).status_code,400)

    def test_store_error_sanitized(self):
        with mock.patch.object(self.service,'dashboard',side_effect=ValueError('private-db-path')):
            r=self.client.get('/mobile/v1/dashboard')
            self.assertEqual(r.status_code,503)
            self.assertEqual(r.json()['detail'],'mobile_local_data_unavailable')
            self.assertNotIn('private-db-path',r.text)

    def test_account_projection_rejects_invalid_amount(self):
        fp,raw=account_projection(example_account())
        raw['equity_usd']='NaN'
        with self.assertRaises(ValueError):
            account_view(raw)
