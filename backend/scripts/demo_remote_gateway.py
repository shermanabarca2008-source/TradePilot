"""Demostración aislada, temporal, sin claves ni proveedores reales."""
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from app.remote_gateway.server import create_app
from app.mobile_settings.auth import TokenFile
from app.mobile_settings.store import ControlStore, CONFIRM_RESUME
from app.mobile_dashboard.service import DashboardService
from app.mobile_notifications.service import NoticeService
from app.scheduled_monitor.store import ScheduleStore
from app.scheduled_monitor.service import Monitor


def main():
    with TemporaryDirectory() as temp:
        root = Path(temp)
        control = ControlStore(root/'control.sqlite3')
        state = control.initialize()
        control.set_pause(False,state['revision'],CONFIRM_RESUME)
        token = TokenFile(root/'remote.key')
        headers = {'Authorization': 'Bearer ' + token.create()}
        dashboard = DashboardService(root/'shadow.sqlite3')
        notices = NoticeService(root/'shadow.sqlite3', pause_fn=lambda: control.read()['persistent_paused'])
        monitor = Monitor(ScheduleStore(root/'monitor.sqlite3'), pause_fn=lambda: control.read()['persistent_paused'],
                          allowed_fn=lambda:True, gate=lambda:None, demo=True)
        client = TestClient(create_app(dashboard, notices, control, monitor, token,
                            gate=lambda:None, allowed=lambda:True, host=''), base_url='http://127.0.0.1')
        assert client.get('/health').status_code == 401
        assert client.get('/health',headers=headers).status_code == 200
        assert client.get('/mobile/v1/dashboard',headers=headers).status_code == 200
        assert client.get('/mobile/v1/notices',headers=headers).status_code == 200
        assert client.get('/mobile/v1/monitor/status',headers=headers).status_code == 200
        assert client.post('/mobile/v1/settings/pause',headers=headers,json={'paused':True}).status_code == 200
        assert control.read()['persistent_paused']
        assert client.post('/mobile/v1/settings/pause',headers=headers,json={'paused':False}).status_code == 400
        print('DEMO OK: 401 sin token; 200 autenticado; pausa persistente; reanudación denegada. Sin red de proveedores.')


if __name__ == '__main__':
    main()
