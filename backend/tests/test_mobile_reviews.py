"""Revisión autenticada y concurrencia sin cuenta ni red financiera."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from fastapi.testclient import TestClient
from fastapi import FastAPI
from app.mobile_settings.auth import TokenFile
from app.mobile_settings import store as controls
from app.mobile_reviews.server import attach, create_app
from app.mobile_reviews.store import ReviewStore, CONFIRMATIONS
from app.paper_proposals.model import ProposalError
from app.risk.policy import pause
from scripts.demo_mobile_reviews import seed, run_demo
from scripts.demo_paper_order import synthetic_fixture

class TestReviews(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store,self.ident,self.clock=seed(self.root/'journal.sqlite3')
        self.token_file=TokenFile(self.root/'local.key')
        self.token=self.token_file.create()
        self.headers={'Authorization':'Bearer '+self.token}
        self.client=TestClient(attach(FastAPI(),self.store,self.token_file,lambda:None,True))
        self.path='/mobile/v1/reviews'
        self.detail=self.path+'/'+str(self.ident)
        self.url=self.detail+'/decision'

    def current(self):
        return self.store.detail(self.ident)['proposal']

    def payload(self,action='acknowledge',version=None):
        return {'action':action,'expected_review_version':self.current()['review_version'] if version is None else version,
                'confirmation':CONFIRMATIONS[action]}

    def post(self,action='acknowledge',version=None):
        return self.client.post(self.url,json=self.payload(action,version),headers=self.headers)

    def test_list_and_safety_flags(self):
        data=self.client.get(self.path,headers=self.headers).json()
        self.assertEqual(data['count'],1)
        self.assertTrue(data['review_only'])
        self.assertTrue(data['demo_mode'])
        for k in ('execution_authorized','order_execution_enabled','live_trading_enabled',
                  'provider_network_used','submitted_to_broker','review_is_execution_approval'):
            self.assertIs(data[k],False)

    def test_detail_audit_and_evidence(self):
        p=self.client.get(self.detail,headers=self.headers).json()['proposal']
        self.assertEqual(p['audit'][0]['reason'],'created_from_shadow')
        self.assertEqual(p['review_version'],p['audit'][-1]['id'])
        self.assertEqual(p['evidence']['reference_estimate']['notional_cap_usd'],'60')
        self.assertNotIn('dedup_key',p)
        self.assertNotIn('order',p)

    def test_missing_token_all_routes(self):
        self.assertEqual(self.client.get(self.path).status_code,401)
        self.assertEqual(self.client.get(self.detail).status_code,401)
        self.assertEqual(self.client.post(self.url,json=self.payload()).status_code,401)

    def test_wrong_token(self):
        self.assertEqual(self.client.get(self.path,headers={'Authorization':'Bearer '+'f'*64}).status_code,401)

    def test_rotated_token(self):
        self.token_file.create(rotate=True)
        self.assertEqual(self.client.get(self.path,headers=self.headers).status_code,401)

    def test_origin_rejected(self):
        self.assertEqual(self.client.post(self.url,json=self.payload(),headers={**self.headers,'Origin':'http://localhost'}).status_code,403)

    def test_acknowledge_is_not_approval(self):
        old=self.current()
        result=self.post().json()
        self.assertTrue(result['review_applied'])
        self.assertFalse(result['execution_authorized'])
        self.assertEqual(result['proposal']['state'],'ACKNOWLEDGED')
        self.assertGreater(result['proposal']['review_version'],old['review_version'])
        self.assertEqual(result['proposal']['audit'][-1]['reason'],'mobile_acknowledged_notice')

    def test_discard_pending(self):
        self.assertEqual(self.post('dismiss').json()['proposal']['state'],'DISMISSED')
        self.assertEqual(self.current()['available_actions'],[])

    def test_discard_after_ack(self):
        self.post()
        self.assertEqual(self.post('dismiss').json()['proposal']['state'],'DISMISSED')
        self.assertEqual(len(self.current()['audit']),3)

    def test_stale_duplicate_conflict(self):
        v=self.current()['review_version']
        self.assertEqual(self.post(version=v).status_code,200)
        self.assertEqual(self.post(version=v).status_code,409)
        self.assertEqual(len(self.current()['audit']),2)

    def test_terminal_not_reactivated(self):
        self.post('dismiss')
        self.assertEqual(self.post().status_code,409)
        self.assertEqual(self.current()['state'],'DISMISSED')

    def test_filter_empty_and_cursor(self):
        self.assertEqual(self.client.get(self.path+'?state=ACKNOWLEDGED',headers=self.headers).json()['count'],0)
        self.assertEqual(self.client.get(self.path+'?before_id=1',headers=self.headers).json()['count'],0)
        self.assertIsNone(self.client.get(self.path+'?limit=1',headers=self.headers).json()['next_before_id'])

    def test_invalid_filter(self):
        self.assertEqual(self.client.get(self.path+'?state=APPROVED',headers=self.headers).status_code,400)

    def test_invalid_limit_and_id(self):
        self.assertEqual(self.client.get(self.path+'?limit=21',headers=self.headers).status_code,422)
        self.assertEqual(self.client.get(self.path+'/0',headers=self.headers).status_code,422)

    def test_missing_record(self):
        self.assertEqual(self.client.get(self.path+'/999',headers=self.headers).status_code,404)

    def test_invalid_fields_no_smuggling(self):
        data={**self.payload(),'side':'buy','qty':1,'execute':True}
        self.assertEqual(self.client.post(self.url,json=data,headers=self.headers).status_code,400)
        self.assertEqual(self.current()['state'],'PENDING_REVIEW')

    def test_unknown_action(self):
        data={**self.payload(),'action':'submit'}
        self.assertEqual(self.client.post(self.url,json=data,headers=self.headers).status_code,400)

    def test_wrong_confirmation(self):
        self.assertEqual(self.client.post(self.url,json={**self.payload(),'confirmation':'CONFIRMO PAPER 1'},headers=self.headers).status_code,400)

    def test_bool_version_rejected(self):
        self.assertEqual(self.client.post(self.url,json={**self.payload(),'expected_review_version':True},headers=self.headers).status_code,400)

    def test_duplicate_json_fields_rejected(self):
        content='{"action":"dismiss","action":"acknowledge","expected_review_version":1,"confirmation":"REVISADA PAPER"}'
        self.assertEqual(self.client.post(self.url,content=content,headers={**self.headers,'Content-Type':'application/json'}).status_code,400)

    def test_large_body_rejected(self):
        self.assertEqual(self.client.post(self.url,json={'action':'x'*5000},headers=self.headers).status_code,413)

    def test_non_json_rejected(self):
        self.assertEqual(self.client.post(self.url,content='yes',headers=self.headers).status_code,415)

    def test_expiry_persisted_on_conflict(self):
        v=self.current()['review_version']
        self.clock[0]+=300
        self.assertEqual(self.post(version=v).status_code,409)
        self.assertEqual(self.current()['state'],'EXPIRED')

    def test_pause_persisted_on_conflict(self):
        v=self.current()['review_version']
        self.store.pause_fn=lambda:True
        self.assertEqual(self.post(version=v).status_code,409)
        self.assertEqual(self.current()['state'],'CANCELED_PAUSE')

    def test_pause_between_snapshot_and_transition(self):
        v=self.current()['review_version']
        values=iter([False,True])
        self.store.pause_fn=lambda:next(values)
        self.assertEqual(self.post(version=v).status_code,409)
        self.store.pause_fn=lambda:False
        self.assertEqual(self.current()['state'],'CANCELED_PAUSE')

    def test_shared_real_gate(self):
        with mock.patch.object(controls,'SETTINGS_PATH',self.root/'control.sqlite3'),mock.patch.dict(
                'os.environ',{'TRADEPILOT_RISK_PAUSED':'false'}):
            self.store.pause_fn=pause
            self.assertTrue(self.store.detail(self.ident)['paused'])
            self.assertEqual(self.current()['state'],'CANCELED_PAUSE')

    def test_superseded(self):
        v=self.current()['review_version']
        self.clock[0]+=61
        # Seed newer observation by using the same persisted journal; bypass
        # scheduler cooldown only for this isolated test of the proposal gate.
        with closing(self.store._connect()) as db, db:
            db.execute("""INSERT INTO shadow_evaluations(symbol,category,selection,paused_at_start,
                started_at,finished_at,state,decision,payload)
                VALUES('AAPL','stock','manual',0,?,?,'RECORDED','BLOCKED','{}')""",
                (self.clock[0],self.clock[0]))
        self.assertEqual(self.post(version=v).status_code,409)
        self.assertEqual(self.current()['state'],'SUPERSEDED')

    def test_concurrent_decisions_one_winner(self):
        v=self.current()['review_version']
        def decide(action):
            try:
                self.store.decide(self.ident,action,v,CONFIRMATIONS[action])
                return True
            except ProposalError:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(decide,['acknowledge','dismiss'])),1)
        self.assertEqual(len(self.current()['audit']),2)

    def test_submission_reservation_blocks_mobile_review(self):
        # Previous phase's fake broker is injected explicitly; never real API.
        svc,broker,pid,clock=synthetic_fixture(self.root/'reserved.sqlite3')
        svc.submit(pid,lambda draft,phrase:phrase)
        reviews=ReviewStore(svc.store.path,clock=lambda:int(clock[0].timestamp()),pause_fn=lambda:False)
        p=reviews.detail(pid)['proposal']
        self.assertTrue(p['has_submission_record'])
        self.assertEqual(p['available_actions'],[])
        with self.assertRaises(ProposalError):
            reviews.decide(pid,'dismiss',p['review_version'],CONFIRMATIONS['dismiss'])
        self.assertEqual(broker.calls,1)

    def test_main_server_keeps_prior_routes(self):
        app=create_app(reviews=self.store,token_file=self.token_file,gate=lambda:None)
        paths={r.path for r in app.routes}
        self.assertTrue({'/health','/mobile/v1/dashboard','/mobile/v1/notices','/mobile/v1/settings',
                         '/mobile/v1/settings/pause','/mobile/v1/reviews','/mobile/v1/reviews/{ident}/decision'}<=paths)
        self.assertFalse(any('orders' in p or 'submit' in p or 'preflight' in p for p in paths))

    def test_demo(self):
        demo=run_demo()
        self.assertTrue(demo['synthetic_demo'])
        self.assertEqual(demo['actual_orders_sent'],0)
        self.assertEqual(demo['dismissed']['proposal']['state'],'DISMISSED')
        self.assertEqual(demo['acknowledged']['proposal']['state'],'ACKNOWLEDGED')
