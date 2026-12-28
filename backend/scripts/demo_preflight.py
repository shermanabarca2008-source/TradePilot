"""Demostración aislada con valores inventados. No llama a API ni crea registros."""
from datetime import datetime,timezone
import json
from app.paper_preflight.checks import (asset_info,quote_info,entry_size,flags,
                                       reconciliation_id,order_observation)
from app.paper_proposals.model import dedup_key
from app.risk.engine import preview
from decimal import Decimal as D


def run_demo():
    symbol='AAPL'
    bar='2026-12-24'
    t=datetime(2026,12,28,15,tzinfo=timezone.utc)
    proposal={'symbol':symbol,'bar_date':bar,'dedup_key':dedup_key(symbol,bar),
              'evidence':{'reference_estimate':{'notional_cap_usd':'60','risk_budget_usd':'3'}}}
    signal={'symbol':symbol,'mode':'paper','order_execution_enabled':False,
            'live_trading_enabled':False,'hypothesis':'BULLISH','last_bar_date':bar,
            'latest_indicators':{'close':'100','atr14':'2'},'news_context':{'status':'available'}}
    internal={'cash':D(300),'equity':D(300),'base':D(300),'buying_power':D(300),
              'held':{},'exposure':D(0)}
    asset=asset_info({'symbol':symbol,'class':'us_equity','status':'active',
                      'tradable':True,'fractionable':True},symbol)
    quote=quote_info({'symbol':symbol,'quote':{'bp':'99.90','ap':'100','bs':100,
                      'as':100,'t':t.isoformat()}},symbol,t)
    plan=preview(symbol,signal,internal)['illustrative_plan']
    estimate=entry_size(proposal,signal,internal,plan,asset,quote)
    return {'status':'SYNTHETIC_CHECKS_PASS','synthetic_data':True,
            'network_used':False,'asset':asset,'quote':quote,'sizing_estimate':estimate,
            'reconciliation_example':order_observation(None,reconciliation_id(proposal),symbol),
            **flags()}


if __name__=='__main__':
    print(json.dumps(run_demo(),ensure_ascii=False,indent=2))
