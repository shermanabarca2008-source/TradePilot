"""Prueba totalmente aislada; no conecta a proveedores ni a la base de producción."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from app.shadow.journal import ShadowJournal
from app.shadow.observation import project
from app.paper_proposals.store import ProposalStore
from app.mobile_notifications.service import NoticeService
from scripts.demo_paper_tracking import fixture,advance

AT=datetime(2026,12,28,15,tzinfo=timezone.utc)

def pending_proposal(path,clock,symbol='AAPL',entry=True):
    raw={'symbol':symbol,'category':'stock','mode':'paper','order_execution_enabled':False,
         'live_trading_enabled':False,'backtest_validated':False,'risk_validated':False,
         'decision':'LIMITS_PASS_SIMULATION' if entry else 'REVIEW_EXIT',
         'strategy_hypothesis':'BULLISH' if entry else 'BEARISH',
         'last_bar_date':'2026-12-24','reasons':['historical_estimate_only'],
         'illustrative_plan':{'reference_close_usd':'100','notional_cap_usd':'60',
              'risk_budget_usd':'3','estimated_loss_at_reference_distance_usd':'2.40',
              'asset_tradability_verified':False,'fractionability_verified':False,
              'live_price_verified':False,'stop_order_created':False} if entry else None}
    journal=ShadowJournal(path,clock=lambda:clock().timestamp())
    store=ProposalStore(path,clock=lambda:clock().timestamp())
    event,_=journal.reserve(symbol,'stock','manual',False)
    decision,payload=project(symbol,'stock',raw)
    event=journal.finish(event['id'],decision,payload)
    return store.from_shadow(event['id'],False)['proposal']

def run_demo():
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/'proposals.db'
        clock=[AT]
        svc=NoticeService(path,clock=lambda:clock[0],pause_fn=lambda:False)
        initial=svc.status()
        pending_proposal(path,lambda:clock[0])
        proposal=svc.status()
        clock[0]+=timedelta(minutes=6)
        expired=svc.status()
        path2=Path(tmp)/'orders.db'
        tracker,_,broker,ident,clock2=fixture(path2)
        notices=NoticeService(path2,clock=lambda:clock2[0],pause_fn=lambda:False)
        before=notices.status()
        advance(broker,clock2,status='partially_filled',filled_qty='0.2',filled_avg_price='100')
        tracker.sync(ident)
        partial=notices.status()
        repeated=notices.status()
        advance(broker,clock2,status='filled',filled_qty=broker.observed['qty'],filled_avg_price='100.05')
        tracker.sync(ident)
        complete=notices.status()
        order_key=lambda feed:next(item['key'] for item in feed['items'] if item['kind']=='order')
        return {'synthetic_demo_only':True,'actual_orders_sent':0,'provider_network_used':False,
                'initial':initial,'proposal':proposal,'expired':expired,'open_order':before,
                'partial_order':partial,'complete_order':complete,
                'partial_key_stable':order_key(partial)==order_key(repeated),
                'complete_key_changed':order_key(complete)!=order_key(partial)}

if __name__=='__main__':
    print(json.dumps(run_demo(),indent=2,ensure_ascii=False))
