"""Demo 100% aislada: SQLite temporal, cotización inventada, bróker falso, sin red."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from decimal import Decimal as D
import json
from app.shadow.journal import ShadowJournal
from app.shadow.observation import project
from app.paper_submission.store import SubmissionStore
from app.paper_submission.service import SubmissionService
from app.paper_submission.model import SubmissionError
from app.paper_preflight.checks import (asset_info,quote_info,entry_size,exit_size,
                                       reconciliation_id,order_observation,flags)
from app.risk.engine import preview

AT=datetime(2026,12,28,15,tzinfo=timezone.utc)
BAR='2026-12-24'
ACCOUNT_ID='aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa'
SYMBOL='AAPL'

class SimulatedBroker:
    def __init__(self,sell=False,uncertain=False):
        self.sell=sell
        self.uncertain=uncertain
        self.calls=0
        self.observed=None

    def account_raw(self):
        return {'id':ACCOUNT_ID,'currency':'USD','status':'ACTIVE','cash':'250' if self.sell else '300',
                'equity':'300','last_equity':'300','buying_power':'250' if self.sell else '300',
                'long_market_value':'50' if self.sell else '0','short_market_value':'0',
                'account_blocked':False,'trading_blocked':False}

    def position_raw(self,symbol):
        return {'symbol':symbol,'asset_class':'us_equity','side':'long',
                'qty':'0.5','qty_available':'0.5'}

    def submit_once(self,order):
        self.calls+=1
        self.observed={**order,'id':'synthetic-broker-order','status':'new',
                       'filled_qty':'0','filled_avg_price':None}
        if self.uncertain:
            raise SubmissionError('broker_transport_or_response_uncertain')
        return self.observed

    def order_lookup(self,client_id):
        return self.observed

def synthetic_fixture(path,sell=False,uncertain=False,symbol=SYMBOL,start=AT):
    clock=[start]
    now=lambda:clock[0]
    seconds=lambda:int(now().timestamp())
    store=SubmissionStore(path,clock=seconds)
    journal=ShadowJournal(path,clock=seconds)
    internal={'cash':D(250 if sell else 300),'equity':D(300),'base':D(300),
              'buying_power':D(250 if sell else 300),'exposure':D(50 if sell else 0),
              'held':{symbol:{'quantity':D('0.5'),'value':D(50)}} if sell else {}}
    signal={'symbol':symbol,'mode':'paper','order_execution_enabled':False,
            'live_trading_enabled':False,'hypothesis':'BEARISH' if sell else 'BULLISH',
            'last_bar_date':BAR,'latest_indicators':{'close':'100','atr14':'2'},
            'news_context':{'status':'available'}}
    plan=preview(symbol,signal,internal)
    raw={'symbol':symbol,'category':'stock','mode':'paper','order_execution_enabled':False,
         'live_trading_enabled':False,'backtest_validated':False,'risk_validated':False,
         'decision':plan['decision'],'strategy_hypothesis':signal['hypothesis'],'last_bar_date':BAR,
         'reasons':plan['reasons'],'illustrative_plan':plan['illustrative_plan']}
    e,_=journal.reserve(symbol,'stock','manual',False)
    decision,data=project(symbol,'stock',raw)
    e=journal.finish(e['id'],decision,data,False)
    p=store.from_shadow(e['id'],False)['proposal']
    pid=p['id']
    store.review(pid,'acknowledge',False)
    broker=SimulatedBroker(sell,uncertain)
    def synthetic_check(proposal_id):
        prop=store.get(proposal_id,False)
        asset=asset_info({'symbol':symbol,'class':'us_equity','status':'active',
                          'tradable':True,'fractionable':True},symbol)
        quote=quote_info({'symbol':symbol,'quote':{'bp':'99.90','ap':'100','bs':100,'as':100,
                        't':now().isoformat()}},symbol,now())
        size=exit_size(symbol,internal,asset,quote) if sell else entry_size(
            prop,signal,internal,plan['illustrative_plan'],asset,quote)
        return {'status':'CHECKS_PASS_REVIEW_ONLY','proposal_id':proposal_id,'symbol':symbol,
                'asset':asset,'quote':quote,'sizing_estimate':size,
                'reconciliation':order_observation(None,reconciliation_id(prop),symbol),
                'fresh_strategy_hypothesis':signal['hypothesis'],'last_bar_date':BAR,
                'checked_at_utc':now().isoformat(),'diagnostic_valid_until_utc':(now()+timedelta(seconds=29)).isoformat(),
                'market_session_verified':True,**flags()}
    service=SubmissionService(store=store,client_factory=lambda:broker,check=synthetic_check,
                              clock=now,enabled_fn=lambda:True,pause_fn=lambda:False,
                              guarded=lambda key,action:action())
    return service,broker,pid,clock

def run_demo():
    with TemporaryDirectory() as tmp:
        base=Path(tmp)
        a,b,pid,_=synthetic_fixture(base/'success.sqlite3')
        first=a.submit(pid,lambda _draft,phrase:phrase)
        try:
            a.submit(pid,lambda _draft,phrase:phrase)
        except SubmissionError as exc:
            duplicate=exc.reason
        else:
            raise AssertionError('La segunda solicitud debía bloquearse.')
        c,d,pid,_=synthetic_fixture(base/'uncertain.sqlite3',uncertain=True)
        unknown=c.submit(pid,lambda _draft,phrase:phrase)
        # El GET sintético encuentra una orden que se había aceptado pese al timeout.
        recovered=c.reconcile(unknown['submission']['id'])
        return {'synthetic_data':True,'network_used':False,'actual_orders_sent':0,
                'successful_flow':first,'duplicate_blocked':duplicate,
                'fake_post_calls':b.calls,'uncertain_flow':unknown,
                'reconciled_flow':recovered,'uncertain_fake_post_calls':d.calls,
                'live_trading_enabled':False}

if __name__=='__main__':
    print(json.dumps(run_demo(),ensure_ascii=False,indent=2))
