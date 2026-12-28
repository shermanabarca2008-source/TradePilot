"""Demostracion totalmente aislada: datos sinteticos y SQLite temporal."""
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from app.shadow.journal import ShadowJournal
from app.shadow.observation import project
from app.paper_proposals.store import ProposalStore


def run_demo():
    # Fecha y datos inventados, no vinculados con la cuenta del usuario.
    clock=[int(datetime(2026,12,28,15,tzinfo=timezone.utc).timestamp())]
    raw={'symbol':'AAPL','category':'stock','mode':'paper','order_execution_enabled':False,
         'live_trading_enabled':False,'backtest_validated':False,'risk_validated':False,
         'decision':'LIMITS_PASS_SIMULATION','strategy_hypothesis':'BULLISH',
         'last_bar_date':'2026-12-24','reasons':['historical_estimate_only'],
         'illustrative_plan':{'reference_close_usd':'100','notional_cap_usd':'60',
             'risk_budget_usd':'3','estimated_loss_at_reference_distance_usd':'2.40',
             'asset_tradability_verified':False,'fractionability_verified':False,
             'live_price_verified':False,'stop_order_created':False}}
    with TemporaryDirectory(prefix='tradepilot-proposal-demo-') as temp:
        path=Path(temp)/'demo.sqlite3'
        journal=ShadowJournal(path,clock=lambda:clock[0])
        proposals=ProposalStore(path,clock=lambda:clock[0])
        event,_=journal.reserve('AAPL','stock','manual',False)
        decision,payload=project('AAPL','stock',raw)
        event=journal.finish(event['id'],decision,payload)
        created=proposals.from_shadow(event['id'],False)
        id_=created['proposal']['id']
        repeated=proposals.from_shadow(event['id'],False)
        accepted=proposals.review(id_,'acknowledge',False)
        clock[0]+=300
        expired=proposals.get(id_,False)
        return {'synthetic_demo':True,'external_calls':0,'persistent_database_used':False,
                'created':created,'duplicate':{'created':repeated['created'],
                    'same_id':repeated['proposal']['id']==id_},
                'acknowledged':{'state':accepted['proposal']['state'],
                    'execution_authorized':accepted['proposal']['execution_authorized']},
                'after_expiry':expired['state'],'audit':proposals.audit(id_,False)}


if __name__=='__main__':
    print(json.dumps(run_demo(),indent=2,ensure_ascii=False))
