"""Servidor dedicado por USB: lectura previa más tres rutas de control autenticadas."""
import json
import os
import sqlite3
from fastapi import HTTPException,Request
from starlette.concurrency import run_in_threadpool
from app.mobile_notifications.server import create_app as create_notices_app
from app.risk.policy import CAPITAL_CAP
from .auth import TokenFile
from .store import ControlStore,SettingsError
from .integration import ensure_gate

MAX_BODY=4096

def environment_paused():
    return os.getenv('TRADEPILOT_RISK_PAUSED','false').strip().lower()!='false'

def report(state):
    env=environment_paused()
    return {'schema_version':1,'mode':'paper','settings_only':True,
            'provider_network_used':False,'order_execution_enabled':False,
            'automation_enabled':False,'live_trading_enabled':False,
            'preferences_applied_to_strategy':False,'active_execution_workflow':'manual_cli_only',
            'effective_risk_cap_usd':str(CAPITAL_CAP),
            'environment_paused':env,
            'effective_paused':env or state['persistent_paused'],
            'settings':state}

def safe(call,*args):
    try:
        return call(*args)
    except SettingsError as exc:
        raise HTTPException(exc.status,exc.reason) from None
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,OverflowError):
        raise HTTPException(503,'mobile_control_unavailable') from None

async def body(request):
    if request.headers.get('content-type','').split(';',1)[0].strip().lower()!='application/json':
        raise HTTPException(415,'json_required')
    contents=bytearray()
    async for chunk in request.stream():
        if len(contents)+len(chunk)>MAX_BODY:
            raise HTTPException(413,'settings_body_too_large')
        contents.extend(chunk)
    try:
        def unique(pairs):
            obj={}
            for k,v in pairs:
                if k in obj:
                    raise ValueError('duplicate')
                obj[k]=v
            return obj
        parsed=json.loads(contents,object_pairs_hook=unique)
        if not isinstance(parsed,dict):
            raise ValueError('object')
    except (ValueError,TypeError):
        raise HTTPException(400,'invalid_settings_json') from None
    return parsed

def create_app(dashboard=None,notices=None,store=None,token_file=None,gate=ensure_gate):
    control=store if store is not None else ControlStore()
    token=token_file if token_file is not None else TokenFile()
    app=create_notices_app(dashboard,notices)

    async def authenticate(request):
        # Native Flutter never needs a browser Origin or cross-origin access.
        if 'origin' in request.headers:
            raise HTTPException(403,'browser_control_not_allowed')
        await run_in_threadpool(safe,token.authorize,request.headers.get('authorization'))
        await run_in_threadpool(safe,gate)

    @app.get('/mobile/v1/settings')
    async def settings(request:Request):
        await authenticate(request)
        return report(await run_in_threadpool(safe,control.read))

    @app.post('/mobile/v1/settings/preferences')
    async def preferences(request:Request):
        await authenticate(request)
        data=await body(request)
        if set(data)!= {'expected_revision','planned_mode','planned_capital_usd','planned_cancel_seconds'}:
            raise HTTPException(400,'invalid_preference_fields')
        return report(await run_in_threadpool(safe,control.preferences,data['expected_revision'],
             data['planned_mode'],data['planned_capital_usd'],data['planned_cancel_seconds']))

    @app.post('/mobile/v1/settings/pause')
    async def pause_control(request:Request):
        await authenticate(request)
        data=await body(request)
        if data=={'paused':True} and type(data['paused']) is bool:
            return report(await run_in_threadpool(safe,control.set_pause,True))
        if set(data)=={'paused','expected_revision','confirmation'} and data['paused'] is False:
            return report(await run_in_threadpool(safe,control.set_pause,False,
                 data['expected_revision'],data['confirmation']))
        raise HTTPException(400,'invalid_pause_fields')

    return app

app=create_app()
