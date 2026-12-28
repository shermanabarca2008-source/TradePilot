"""Control local, autenticación y pausa transversal. Sin red ni base real."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,mock
import os
import sqlite3
from fastapi.testclient import TestClient
from app.mobile_settings import store
from app.mobile_settings.auth import TokenFile
from app.mobile_settings.integration import ensure_gate
from app.mobile_settings.server import create_app
from app.mobile_dashboard.service import DashboardService
from app.mobile_notifications.service import NoticeService
from app.risk.policy import pause
from app.paper_submission.client import PaperSubmissionClient,BeforeSendPaused
from scripts.demo_paper_order import synthetic_fixture
from scripts.install_mobile_settings import patch_policy,patch_client,patch_submission,patch_tests

class LocalControlFixture(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/'settings.sqlite3'
        self.patch=mock.patch.object(store,'SETTINGS_PATH',self.path)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.env=mock.patch.dict(os.environ,{'TRADEPILOT_RISK_PAUSED':'false'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.control=store.ControlStore()

    def initialize(self):
        return self.control.initialize()

    def resume(self):
        r=self.control.read()
        return self.control.set_pause(False,r['revision'],store.CONFIRM_RESUME)

class TestState(LocalControlFixture):
    def test_missing_fails_closed(self):
        self.assertTrue(pause())
        self.assertFalse(self.path.exists())

    def test_initialize_paused(self):
        j=self.initialize()
        self.assertTrue(j['persistent_paused'])
        self.assertEqual(j['planned_mode'],'manual_confirmation')
        self.assertEqual(j['planned_capital_usd'],300)
        self.assertEqual(j['revision'],1)
        self.assertTrue(pause())

    def test_initialization_does_not_reset(self):
        self.initialize()
        self.resume()
        r=self.control.preferences(2,'automatic',200,90)
        self.assertEqual(self.control.initialize(),r)
        self.assertFalse(pause())

    def test_resume_requires_confirmation(self):
        self.initialize()
        with self.assertRaises(store.SettingsError):
            self.control.set_pause(False,1,'no')
        self.assertTrue(pause())

    def test_pause_and_resume_persist(self):
        self.initialize()
        self.assertFalse(self.resume()['persistent_paused'])
        self.assertFalse(store.ControlStore().read()['persistent_paused'])
        self.assertFalse(pause())
        j=self.control.set_pause(True)
        self.assertTrue(j['persistent_paused'])
        self.assertTrue(pause())
        self.assertTrue(store.ControlStore().read()['persistent_paused'])

    def test_environment_precedence_and_invalid(self):
        self.initialize()
        self.resume()
        for value in ('true','invalid',''):
            with self.subTest(value=value),mock.patch.dict(os.environ,{'TRADEPILOT_RISK_PAUSED':value}):
                self.assertTrue(pause())
        self.assertFalse(pause())

    def test_preferences_do_not_resume(self):
        self.initialize()
        r=self.control.preferences(1,'automatic',100,120)
        self.assertTrue(r['persistent_paused'])
        self.assertTrue(pause())

    def test_invalid_preference_fields_values(self):
        self.initialize()
        for mode,capital,window in (('live',300,60),('automatic',301,60),('automatic',99,60),
            ('automatic',True,60),('automatic',300,29),('automatic',300,301)):
            with self.subTest(mode=mode,capital=capital,window=window),self.assertRaises(store.SettingsError):
                self.control.preferences(1,mode,capital,window)
        self.assertEqual(self.control.read()['revision'],1)

    def test_revision_conflict(self):
        self.initialize()
        self.control.preferences(1,'automatic',200,60)
        with self.assertRaises(store.SettingsError) as cm:
            self.control.preferences(1,'manual_confirmation',300,60)
        self.assertEqual(cm.exception.status,409)

    def test_stale_resume_rejected(self):
        self.initialize()
        self.control.preferences(1,'automatic',200,60)
        with self.assertRaises(store.SettingsError):
            self.control.set_pause(False,1,store.CONFIRM_RESUME)
        self.assertTrue(pause())

    def test_pause_idempotent(self):
        r=self.initialize()
        self.assertEqual(self.control.set_pause(True),r)
        self.resume()
        paused=self.control.set_pause(True)
        self.assertEqual(self.control.set_pause(True),paused)

    def test_concurrent_preferences_one_winner(self):
        self.initialize()
        def change(capital):
            try:
                self.control.preferences(1,'automatic',capital,60)
                return True
            except store.SettingsError as e:
                self.assertEqual(e.status,409)
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(change,[150,200])),1)

    def test_corruption_and_deletion_fail_closed(self):
        self.initialize()
        self.resume()
        self.assertFalse(pause())
        self.path.unlink()
        self.assertTrue(pause())
        self.path.write_bytes(b'invalid sqlite')
        self.assertTrue(pause())

    def test_audit_mismatch_fails_closed(self):
        self.initialize()
        self.resume()
        with sqlite3.connect(self.path) as db:
            db.execute('DELETE FROM control_audit WHERE revision=2')
        self.assertTrue(pause())

    def test_audit_keeps_revisions(self):
        self.initialize()
        self.resume()
        self.control.preferences(2,'cancellation_window',250,90)
        self.control.set_pause(True)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT action FROM control_audit ORDER BY revision').fetchall(),
                [('INITIALIZED',),('RESUMED',),('PREFERENCES',),('PAUSED',)])

    def test_gate_markers(self):
        ensure_gate()
        with mock.patch('app.risk.policy.MOBILE_PAUSE_GATE_VERSION',0):
            with self.assertRaises(store.SettingsError):
                ensure_gate()

    def test_final_transport_checks_pause(self):
        self.initialize()
        svc,_,pid,_=synthetic_fixture(self.root/'orders.sqlite3')
        order=svc.preview(pid)['draft']['order']
        with mock.patch.dict(os.environ,{'ALPACA_PAPER_KEY_ID':'fake','ALPACA_PAPER_SECRET_KEY':'fake',
                    'TRADEPILOT_PAPER_SUBMISSION_ENABLED':'true'}),mock.patch('httpx.post') as send:
            with self.assertRaises(BeforeSendPaused):
                PaperSubmissionClient().submit_once(order)
            send.assert_not_called()

    def test_final_pause_aborts_reserved_before_post(self):
        svc,broker,pid,_=synthetic_fixture(self.root/'orders.sqlite3')
        broker.submit_once=mock.Mock(side_effect=BeforeSendPaused('mobile_pause_before_post'))
        r=svc.submit(pid,lambda draft,phrase:phrase)
        self.assertEqual(r['status'],'ABORTED_BEFORE_SEND')
        self.assertFalse(r['request_attempted'])
        self.assertFalse(r['submission']['blocks_new_submissions'])

class TestToken(LocalControlFixture):
    def test_create_private_and_reuse(self):
        f=TokenFile(self.root/'token.key')
        token=f.create()
        self.assertEqual(len(token),64)
        self.assertEqual(os.stat(f.path).st_mode & 0o777,0o600)
        self.assertEqual(f.create(),token)
        f.authorize('Bearer '+token)

    def test_rotate_revokes(self):
        f=TokenFile(self.root/'token.key')
        old=f.create()
        new=f.create(rotate=True)
        self.assertNotEqual(old,new)
        with self.assertRaises(store.SettingsError):
            f.authorize('Bearer '+old)
        f.authorize('Bearer '+new)

    def test_permissions_and_missing(self):
        f=TokenFile(self.root/'token.key')
        with self.assertRaises(store.SettingsError):
            f.read()
        f.create()
        os.chmod(f.path,0o644)
        with self.assertRaises(store.SettingsError):
            f.read()

    def test_refuses_symlink(self):
        f=TokenFile(self.root/'token.key')
        f.create()
        alias=self.root/'alias.key'
        alias.symlink_to(f.path)
        with self.assertRaises(store.SettingsError):
            TokenFile(alias).read()

class TestHttp(LocalControlFixture):
    def setUp(self):
        super().setUp()
        self.initialize()
        self.token_file=TokenFile(self.root/'token.key')
        self.token=self.token_file.create()
        self.headers={'Authorization':'Bearer '+self.token}
        journal=self.root/'journal.sqlite3'
        self.client=TestClient(create_app(DashboardService(journal),NoticeService(journal),
            self.control,self.token_file),base_url='http://127.0.0.1')
        self.addCleanup(self.client.close)
        self.base='/mobile/v1/settings'

    def test_auth_required_and_wrong(self):
        self.assertEqual(self.client.get(self.base).status_code,401)
        self.assertEqual(self.client.get(self.base,headers={'Authorization':'Bearer '+'a'*64}).status_code,401)
        self.assertEqual(self.client.post(self.base+'/pause',json={'paused':True}).status_code,401)

    def test_read_status_no_secret_or_execution(self):
        r=self.client.get(self.base,headers=self.headers)
        j=r.json()
        self.assertEqual(r.status_code,200)
        self.assertTrue(j['effective_paused'])
        self.assertFalse(j['automation_enabled'])
        self.assertFalse(j['order_execution_enabled'])
        self.assertFalse(j['preferences_applied_to_strategy'])
        self.assertEqual(j['effective_risk_cap_usd'],'300')
        self.assertNotIn(self.token,r.text)

    def test_preference_changes_only_planned(self):
        r=self.client.post(self.base+'/preferences',headers=self.headers,
            json={'expected_revision':1,'planned_mode':'automatic','planned_capital_usd':100,'planned_cancel_seconds':60})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()['settings']['planned_mode'],'automatic')
        self.assertEqual(r.json()['effective_risk_cap_usd'],'300')
        self.assertFalse(r.json()['automation_enabled'])
        self.assertTrue(pause())

    def test_pause_resume_dashboard_consistency(self):
        r=self.client.post(self.base+'/pause',headers=self.headers,
            json={'paused':False,'expected_revision':1,'confirmation':'REANUDAR PAPER'})
        self.assertEqual(r.status_code,200)
        self.assertFalse(r.json()['effective_paused'])
        self.assertFalse(self.client.get('/mobile/v1/dashboard').json()['risk_policy']['paused'])
        r=self.client.post(self.base+'/pause',headers=self.headers,json={'paused':True})
        self.assertTrue(r.json()['effective_paused'])
        self.assertTrue(self.client.get('/mobile/v1/dashboard').json()['risk_policy']['paused'])

    def test_invalid_fields_no_mutation(self):
        for obj in ({'paused':1},{'paused':False},{'paused':True,'order':{}},
                    {'paused':False,'expected_revision':True,'confirmation':'REANUDAR PAPER'}):
            with self.subTest(obj=obj):
                self.assertEqual(self.client.post(self.base+'/pause',headers=self.headers,json=obj).status_code,400)
        self.assertEqual(self.control.read()['revision'],1)

    def test_revision_conflict_report(self):
        self.control.preferences(1,'automatic',200,60)
        r=self.client.post(self.base+'/pause',headers=self.headers,
            json={'paused':False,'expected_revision':1,'confirmation':'REANUDAR PAPER'})
        self.assertEqual(r.status_code,409)
        self.assertTrue(pause())

    def test_json_body_limits_and_duplicate(self):
        h={**self.headers,'Content-Type':'application/json'}
        self.assertEqual(self.client.post(self.base+'/pause',headers=h,content=' '*4097).status_code,413)
        self.assertEqual(self.client.post(self.base+'/pause',headers=h,content='{"paused":true,"paused":false}').status_code,400)
        self.assertEqual(self.client.post(self.base+'/pause',headers=self.headers,content='x').status_code,415)

    def test_browser_origin_rejected(self):
        self.assertEqual(self.client.get(self.base,headers={**self.headers,'Origin':'http://local.test'}).status_code,403)

    def test_gate_required(self):
        with mock.patch('app.paper_submission.client.MOBILE_PAUSE_GATE_VERSION',0):
            self.assertEqual(self.client.get(self.base,headers=self.headers).status_code,503)

    def test_preserved_previous_endpoints_and_no_orders(self):
        self.assertEqual(self.client.get('/health').status_code,200)
        self.assertEqual(self.client.get('/mobile/v1/dashboard').status_code,200)
        self.assertEqual(self.client.get('/mobile/v1/notices').status_code,200)
        self.assertEqual(self.client.post('/paper/orders',headers=self.headers,json={}).status_code,404)
        self.assertEqual(self.client.post('/mobile/v1/notices',headers=self.headers,json={}).status_code,405)

    def test_no_network(self):
        with mock.patch('httpx.get',side_effect=AssertionError('provider GET')),mock.patch('httpx.post',side_effect=AssertionError('provider POST')):
            r=self.client.get(self.base,headers=self.headers)
            self.assertFalse(r.json()['provider_network_used'])

    def test_corruption_is_safe_http_error(self):
        self.path.unlink()
        r=self.client.get(self.base,headers=self.headers)
        self.assertEqual(r.status_code,503)
        self.assertTrue(pause())

class TestInstaller(TestCase):
    def test_patch_is_idempotent_on_integrated_files(self):
        root=Path(__file__).resolve().parents[1]
        for path,fn in [('app/risk/policy.py',patch_policy),('app/paper_submission/client.py',patch_client),
                        ('app/paper_submission/service.py',patch_submission),('tests/conftest.py',patch_tests)]:
            with self.subTest(path=path):
                raw=(root/path).read_text()
                self.assertEqual(fn(raw),raw)

    def test_patch_refuses_unknown_policy(self):
        with self.assertRaises(ValueError):
            patch_policy('custom')
