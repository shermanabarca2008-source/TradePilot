"""Consulta autenticada de agenda; no inicia workers en FastAPI."""
import sqlite3
from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from app.mobile_reviews.server import create_app as reviews_app
from app.mobile_settings.auth import TokenFile
from app.mobile_settings.server import safe
from app.mobile_settings.integration import ensure_gate
from .service import Monitor
from .store import ScheduleError

def local_status(monitor):
    try:
        return monitor.status()
    except (ScheduleError,sqlite3.Error,OSError,ValueError,TypeError,KeyError,ArithmeticError):
        raise HTTPException(503,'scheduled_monitor_state_unavailable') from None

def create_app(dashboard=None,notices=None,control=None,reviews=None,token_file=None,gate=ensure_gate,monitor=None):
    token=token_file if token_file is not None else TokenFile()
    monitor=monitor if monitor is not None else Monitor(gate=gate)
    app=reviews_app(dashboard,notices,control,reviews,token,gate)

    @app.get('/mobile/v1/monitor/status')
    async def status(request:Request):
        if 'origin' in request.headers:
            raise HTTPException(403,'browser_control_not_allowed')
        await run_in_threadpool(safe,token.authorize,request.headers.get('authorization'))
        await run_in_threadpool(safe,gate)
        return await run_in_threadpool(local_status,monitor)

    return app

app=create_app()
