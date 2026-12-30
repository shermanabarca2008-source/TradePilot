"""Gateway independiente: sin rutas de ejecución, sin llamadas a proveedores."""
import os
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Depends
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.mobile_dashboard.service import DashboardService
from app.mobile_notifications.service import NoticeService
from app.mobile_settings.auth import TokenFile
from app.mobile_settings.integration import ensure_gate
from app.mobile_settings.server import body, report, safe
from app.mobile_settings.store import ControlStore
from app.paper_proposals.model import ProposalError
from app.paper_submission.model import SubmissionError
from app.scheduled_monitor.server import local_status
from app.scheduled_monitor.service import Monitor, enabled_for_review

TOKEN_PATH = Path(__file__).resolve().parents[2] / 'data' / 'remote_access_token.key'
HOST_PATTERN = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.ts\.net\Z')


def allowed_host(host):
    if not isinstance(host, str) or HOST_PATTERN.fullmatch(host) is None:
        raise ValueError('invalid_remote_host')
    return host


def read_local(fn):
    try:
        return safe(fn)
    except (ProposalError, SubmissionError, AttributeError, ArithmeticError):
        raise HTTPException(503, 'remote_local_data_unavailable') from None


def create_app(dashboard=None, notices=None, control=None, monitor=None,
               token=None, gate=ensure_gate, allowed=enabled_for_review, host=None):
    dashboard = dashboard if dashboard is not None else DashboardService()
    notices = notices if notices is not None else NoticeService(dashboard.path)
    control = control if control is not None else ControlStore()
    monitor = monitor if monitor is not None else Monitor(gate=gate)
    token = token if token is not None else TokenFile(TOKEN_PATH)
    hostname = os.getenv('TRADEPILOT_REMOTE_HOST', '') if host is None else host
    hosts = ['127.0.0.1', 'localhost']
    if hostname:
        hosts.append(allowed_host(hostname))

    async def authenticated(request: Request):
        if 'origin' in request.headers:
            raise HTTPException(403, 'browser_not_allowed')
        if len(request.headers.getlist('authorization')) != 1:
            raise HTTPException(401, 'control_auth_required')
        await run_in_threadpool(safe, token.authorize, request.headers.get('authorization'))
        await run_in_threadpool(safe, gate)
        if allowed() is not True:
            raise HTTPException(503, 'paper_submission_must_be_disabled')

    app = FastAPI(title='TradePilot private Paper', docs_url=None, redoc_url=None,
                  openapi_url=None, dependencies=[Depends(authenticated)], redirect_slashes=False)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts, www_redirect=False)

    @app.middleware('http')
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.get('/health')
    def health():
        return {'status': 'ok', 'service': 'tradepilot_remote', 'mode': 'paper',
                'order_execution_enabled': False, 'live_trading_enabled': False,
                'emergency_pause_only': True}

    @app.get('/mobile/v1/dashboard')
    def get_dashboard():
        return read_local(dashboard.dashboard)

    @app.get('/mobile/v1/notices')
    def get_notices():
        return read_local(notices.status)

    @app.get('/mobile/v1/monitor/status')
    def get_monitor():
        return local_status(monitor)

    @app.get('/mobile/v1/settings')
    def settings():
        return report(safe(control.read))

    @app.post('/mobile/v1/settings/pause')
    async def pause(request: Request):
        data = await body(request)
        if set(data) != {'paused'} or data['paused'] is not True:
            raise HTTPException(400, 'remote_pause_only')
        return report(await run_in_threadpool(safe, control.set_pause, True))

    return app


app = create_app()
