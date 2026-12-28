"""Gateway USB privado; ninguna ruta de preflight, reserva o envío de órdenes."""
import sqlite3
from fastapi import HTTPException, Request, Query, Path as ApiPath
from starlette.concurrency import run_in_threadpool
from app.mobile_settings.server import create_app as settings_app, body, safe
from app.mobile_settings.auth import TokenFile
from app.mobile_settings.integration import ensure_gate
from app.paper_proposals.model import ProposalError
from app.paper_submission.model import SubmissionError
from .store import ReviewStore

def envelope(data, demo):
    return {**data,'schema_version':1,'mode':'paper','review_only':True,'demo_mode':demo,
            'execution_authorized':False,'order_execution_enabled':False,
            'live_trading_enabled':False,'provider_network_used':False,
            'submitted_to_broker':False,'review_is_execution_approval':False}

def local(call,*args):
    try:
        return call(*args)
    except ProposalError as e:
        raise HTTPException(e.status,e.reason) from None
    except (SubmissionError,sqlite3.Error,OSError,ValueError,TypeError,KeyError,ArithmeticError):
        raise HTTPException(503,'mobile_review_unavailable') from None

def attach(app, reviews, token, gate, demo=False):
    async def auth(request):
        if 'origin' in request.headers:
            raise HTTPException(403,'browser_control_not_allowed')
        await run_in_threadpool(safe,token.authorize,request.headers.get('authorization'))
        await run_in_threadpool(safe,gate)

    @app.get('/mobile/v1/reviews')
    async def page(request: Request, state: str|None=None,
                   before_id: int|None=Query(None,ge=1,le=2**63-1),
                   limit: int=Query(10,ge=1,le=20)):
        await auth(request)
        result=await run_in_threadpool(local,reviews.page,state,before_id,limit)
        return envelope(result,demo)

    @app.get('/mobile/v1/reviews/{ident}')
    async def detail(request: Request, ident: int=ApiPath(...,ge=1,le=2**63-1)):
        await auth(request)
        return envelope(await run_in_threadpool(local,reviews.detail,ident),demo)

    @app.post('/mobile/v1/reviews/{ident}/decision')
    async def decision(request: Request, ident: int=ApiPath(...,ge=1,le=2**63-1)):
        await auth(request)
        data=await body(request)
        if set(data)!={'action','expected_review_version','confirmation'}:
            raise HTTPException(400,'invalid_review_fields')
        return envelope(await run_in_threadpool(local,reviews.decide,ident,data['action'],
                        data['expected_review_version'],data['confirmation']),demo)
    return app

def create_app(dashboard=None, notices=None, control=None, reviews=None, token_file=None, gate=ensure_gate):
    token=token_file if token_file is not None else TokenFile()
    app=settings_app(dashboard,notices,control,token,gate)
    return attach(app,reviews if reviews is not None else ReviewStore(),token,gate)

app=create_app()
