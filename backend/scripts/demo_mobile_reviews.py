"""Datos inventados, reloj fijo, BD y token temporales, sin proveedores."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime, timezone
from app.shadow.journal import ShadowJournal
from app.shadow.observation import project
from app.mobile_reviews.store import ReviewStore, CONFIRMATIONS
from app.mobile_reviews.server import attach, envelope
from app.mobile_settings.auth import TokenFile
from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

AT=int(datetime(2026,12,28,15,tzinfo=timezone.utc).timestamp())
def seed(path):
    clock=[AT]
    journal=ShadowJournal(path,clock=lambda:clock[0])
    review=ReviewStore(path,clock=lambda:clock[0],pause_fn=lambda:False)
    raw={'symbol':'AAPL','category':'stock','mode':'paper','order_execution_enabled':False,
         'live_trading_enabled':False,'backtest_validated':False,'risk_validated':False,
         'decision':'LIMITS_PASS_SIMULATION','strategy_hypothesis':'BULLISH',
         'last_bar_date':'2026-12-24','reasons':['historical_estimate_only'],
         'illustrative_plan':{'reference_close_usd':'100','notional_cap_usd':'60',
             'risk_budget_usd':'3','estimated_loss_at_reference_distance_usd':'2.40',
             'asset_tradability_verified':False,'fractionability_verified':False,
             'live_price_verified':False,'stop_order_created':False}}
    event,_=journal.reserve('AAPL','stock','manual',False)
    decision,payload=project('AAPL','stock',raw)
    event=journal.finish(event['id'],decision,payload)
    ident=review.from_shadow(event['id'],False)['proposal']['id']
    return review,ident,clock

def run_demo():
    with TemporaryDirectory(prefix='tradepilot-reviews-') as tmp:
        store,ident,clock=seed(Path(tmp)/'demo.sqlite3')
        before=envelope(store.page(),True)
        p=before['items'][0]
        ack=envelope(store.decide(ident,'acknowledge',p['review_version'],CONFIRMATIONS['acknowledge']),True)
        discard=envelope(store.decide(ident,'dismiss',ack['proposal']['review_version'],CONFIRMATIONS['dismiss']),True)
        return {'synthetic_demo':True,'provider_network_used':False,'actual_orders_sent':0,
                'before':before,'acknowledged':ack,'dismissed':discard}

def serve():
    import uvicorn
    with TemporaryDirectory(prefix='tradepilot-reviews-') as tmp:
        store,_,_=seed(Path(tmp)/'demo.sqlite3')
        token=TokenFile(Path(tmp)/'demo.key')
        secret=token.create()
        app=FastAPI(title='TradePilot DEMO aislado',docs_url=None,redoc_url=None,openapi_url=None)
        app.add_middleware(TrustedHostMiddleware,allowed_hosts=['127.0.0.1','localhost'])
        @app.middleware('http')
        async def no_cache(request, call_next):
            response=await call_next(request)
            response.headers['Cache-Control']='no-store'
            return response
        attach(app,store,token,lambda:None,demo=True)
        print('DEMO sintética (no usa cuenta ni diario real). Solo puerto 8002.',flush=True)
        print('Token DEMO temporal (no compartir):',secret,flush=True)
        uvicorn.run(app,host='127.0.0.1',port=8002)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--serve',action='store_true')
    args=parser.parse_args()
    if args.serve:
        serve()
    else:
        print(json.dumps(run_demo(),indent=2,ensure_ascii=False))
