from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import os
import sqlite3

from fastapi.testclient import TestClient
from app.mobile_settings.auth import TokenFile
from app.mobile_settings.store import ControlStore, CONFIRM_RESUME
from app.remote_gateway.server import create_app, allowed_host
from app.scheduled_monitor.store import ScheduleStore, worker_lock, ScheduleError
from scripts.export_deploy_state import export


class RemoteTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.control = ControlStore(self.root / 'control.sqlite3')
        state = self.control.initialize()
        self.control.set_pause(False, state['revision'], CONFIRM_RESUME)
        self.token = TokenFile(self.root / 'remote.key')
        self.secret = self.token.create()
        self.headers = {'Authorization': 'Bearer ' + self.secret}
        self.dashboard = mock.Mock()
        self.dashboard.dashboard.return_value = {'mode': 'paper', 'fixture': True}
        self.notices = mock.Mock()
        self.notices.status.return_value = {'items': []}
        self.monitor = mock.Mock()
        self.monitor.status.return_value = {'status': 'fixture'}
        self.gate = mock.Mock()
        self.allowed = mock.Mock(return_value=True)
        self.client = TestClient(create_app(self.dashboard, self.notices, self.control,
            self.monitor, self.token, self.gate, self.allowed, host='tp.private.ts.net'),
            base_url='https://tp.private.ts.net')

    def test_all_reads_require_auth(self):
        for route in ('/health', '/mobile/v1/dashboard', '/mobile/v1/notices',
                      '/mobile/v1/monitor/status', '/mobile/v1/settings'):
            with self.subTest(route=route):
                self.assertEqual(self.client.get(route).status_code, 401)
                result = self.client.get(route, headers=self.headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.headers['cache-control'], 'no-store')

    def test_wrong_token(self):
        self.assertEqual(self.client.get('/health', headers={
            'Authorization': 'Bearer ' + '0'*64}).status_code, 401)
        self.gate.assert_not_called()

    def test_no_browser_origin(self):
        self.assertEqual(self.client.get('/health', headers={
            **self.headers, 'Origin': 'https://other.example'}).status_code, 403)

    def test_untrusted_host(self):
        self.assertEqual(self.client.get('/health', headers={
            **self.headers, 'Host': 'other.example'}).status_code, 400)

    def test_submission_gate(self):
        self.allowed.return_value = False
        self.assertEqual(self.client.get('/mobile/v1/dashboard', headers=self.headers).status_code, 503)
        self.dashboard.dashboard.assert_not_called()

    def test_pause_authenticated_and_durable(self):
        route = '/mobile/v1/settings/pause'
        self.assertEqual(self.client.post(route, json={'paused':True}).status_code, 401)
        self.assertFalse(self.control.read()['persistent_paused'])
        response = self.client.post(route, json={'paused':True}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['effective_paused'])
        self.assertTrue(self.control.read()['persistent_paused'])

    def test_no_resume_or_extra_fields(self):
        for payload in ({'paused':False}, {'paused':1}, {'paused':True,'extra':True}, {}):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post('/mobile/v1/settings/pause', json=payload,
                    headers=self.headers).status_code, 400)
        self.assertFalse(self.control.read()['persistent_paused'])

    def test_duplicate_and_large_json(self):
        path = '/mobile/v1/settings/pause'
        h = {**self.headers, 'Content-Type':'application/json'}
        self.assertEqual(self.client.post(path, content='{"paused":true,"paused":true}', headers=h).status_code, 400)
        self.assertEqual(self.client.post(path, content=' '*4097, headers=h).status_code, 413)

    def test_no_other_routes(self):
        for path in ('/docs','/openapi.json','/broker/paper/account',
                     '/paper/proposals','/mobile/v1/settings/preferences',
                     '/mobile/v1/reviews/1/ack'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path, headers=self.headers).status_code, 404)
                self.assertEqual(self.client.post(path, headers=self.headers, json={}).status_code, 404)

    def test_rotation_revokes_old_token(self):
        secret = self.token.create(rotate=True)
        self.assertEqual(self.client.get('/health', headers=self.headers).status_code, 401)
        self.assertEqual(self.client.get('/health', headers={'Authorization':'Bearer '+secret}).status_code, 200)

    def test_strict_host(self):
        self.assertEqual(allowed_host('tp.private.ts.net'), 'tp.private.ts.net')
        for value in ('https://tp.private.ts.net','tp.private.ts.net/','x.com','*.ts.net',
                      'tp.private.ts.net:443','tp.private.ts.net\n'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                allowed_host(value)


class ExportTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / 'data'
        self.control = ControlStore(self.data / 'mobile_settings.sqlite3')
        self.control.initialize()
        self.dest = self.root / 'backup'
        self.patches = mock.patch.dict(os.environ, {'TRADEPILOT_PAPER_SUBMISSION_ENABLED':'false'})
        self.patches.start()
        self.addCleanup(self.patches.stop)

    def test_export_data_not_token(self):
        path = self.data / 'twelve_data_credits.sqlite3'
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE foo(x)')
        db.execute('INSERT INTO foo VALUES (13)')
        db.commit()
        (self.data / 'remote_access_token.key').write_text('not exported')
        names = export(self.dest, self.data)
        self.assertEqual(names, ['mobile_settings.sqlite3','twelve_data_credits.sqlite3'])
        with sqlite3.connect(self.dest / path.name) as copied:
            self.assertEqual(copied.execute('SELECT x FROM foo').fetchone(), (13,))
        self.assertFalse((self.dest / 'remote_access_token.key').exists())
        self.assertEqual(self.dest.stat().st_mode & 0o777, 0o700)

    def test_no_overwrite(self):
        self.dest.mkdir()
        with self.assertRaises(FileExistsError):
            export(self.dest, self.data)

    def test_unpaused_refused(self):
        self.control.set_pause(False, self.control.read()['revision'], CONFIRM_RESUME)
        with self.assertRaises(ValueError):
            export(self.dest, self.data)
        self.assertFalse(self.dest.exists())

    def test_worker_refused(self):
        with worker_lock(ScheduleStore(self.data/'scheduled_monitor.sqlite3').lock_path):
            with self.assertRaises(ScheduleError):
                export(self.dest, self.data)

    def test_unknown_db_refused(self):
        (self.data/'unknown.db').touch()
        with self.assertRaises(ValueError):
            export(self.dest, self.data)
