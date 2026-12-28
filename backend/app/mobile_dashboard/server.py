"""Servidor dedicado al cable USB: no expone ningún router de escritura."""
import sqlite3
from fastapi import FastAPI,HTTPException,Request
from starlette.middleware.trustedhost import TrustedHostMiddleware
from app.paper_submission.model import SubmissionError
from app.paper_proposals.model import ProposalError
from .service import DashboardService

def create_app(service=None):
    dashboard=service if service is not None else DashboardService()
    app=FastAPI(title='TradePilot Mobile Readonly',docs_url=None,redoc_url=None,openapi_url=None)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=['127.0.0.1','localhost'])

    @app.middleware('http')
    async def prevent_cache(request:Request,call_next):
        response=await call_next(request)
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        return response

    @app.get('/health')
    def health():
        return {'status':'ok','service':'tradepilot_mobile','schema_version':1,
                'mode':'paper','mobile_read_only':True}

    @app.get('/mobile/v1/dashboard')
    def read_dashboard():
        try:
            return dashboard.dashboard()
        except (SubmissionError,ProposalError,sqlite3.Error,OSError,ValueError,TypeError,
                KeyError,AttributeError,ArithmeticError):
            raise HTTPException(503,'mobile_local_data_unavailable') from None

    return app

app=create_app()
