"""Reduce la salida de riesgo a evidencia descriptiva. Nunca construye una orden."""
from datetime import date
import re
from app.risk.policy import number, fmt, CAPITAL_CAP, POSITION_FRACTION, RISK_FRACTION, MIN_NOTIONAL
from app.strategies.rules import RULESET

ACTIONS = {'LIMITS_PASS_SIMULATION':'ENTRY_CANDIDATE_REVIEW_ONLY',
           'REVIEW_EXIT':'EXIT_REVIEW_ONLY','WAIT':'NO_ACTION','BLOCKED':'NO_ACTION'}
PLAN_FIELDS = ('reference_close_usd','notional_cap_usd','risk_budget_usd',
               'estimated_loss_at_reference_distance_usd')


class ObservationError(ValueError):
    pass


def failure(reason):
    return {'shadow_action':'NO_ACTION','reason_codes':[reason],
            'strategy_hypothesis':None,'last_bar_date':None,
            'reference_estimate':None,'ruleset':RULESET,'risk_policy_version':'paper-risk-v1'}


def project(symbol,category,result):
    if (not isinstance(result,dict) or result.get('symbol')!=symbol
            or result.get('category')!=category or result.get('mode')!='paper'
            or any(result.get(k) is not False for k in ('order_execution_enabled','live_trading_enabled',
                                                         'backtest_validated','risk_validated'))):
        raise ObservationError('invalid_risk_response')
    decision=result.get('decision')
    if decision not in ACTIONS:
        raise ObservationError('invalid_risk_response')
    reasons=result.get('reasons')
    if (not isinstance(reasons,list) or not 1<=len(reasons)<=20
            or any(not isinstance(r,str) or not re.fullmatch(r'[a-z0-9_]{1,80}',r) for r in reasons)):
        raise ObservationError('invalid_risk_response')
    signal=result.get('strategy_hypothesis')
    if signal not in (None,'WAIT','BULLISH','BEARISH'):
        raise ObservationError('invalid_risk_response')
    bar=result.get('last_bar_date')
    if bar is not None:
        try:
            if date.fromisoformat(bar).isoformat()!=bar:
                raise ValueError
        except (TypeError,ValueError):
            raise ObservationError('invalid_risk_response') from None
    estimate=None
    if decision=='LIMITS_PASS_SIMULATION':
        plan=result.get('illustrative_plan')
        if (signal!='BULLISH' or bar is None or not isinstance(plan,dict)
                or any(plan.get(k) is not False for k in ('live_price_verified','asset_tradability_verified',
                                                         'fractionability_verified','stop_order_created'))):
            raise ObservationError('invalid_risk_response')
        try:
            estimates={k:number(plan[k]) for k in PLAN_FIELDS}
            if (any(v<=0 for v in estimates.values())
                    or estimates['estimated_loss_at_reference_distance_usd']>estimates['risk_budget_usd']
                    or not MIN_NOTIONAL<=estimates['notional_cap_usd']<=CAPITAL_CAP*POSITION_FRACTION
                    or estimates['risk_budget_usd']>CAPITAL_CAP*RISK_FRACTION):
                raise ValueError
            estimate={k:fmt(v) for k,v in estimates.items()}
        except (KeyError,ValueError,ArithmeticError):
            raise ObservationError('invalid_risk_response') from None
    elif decision=='REVIEW_EXIT' and (signal!='BEARISH' or bar is None):
        raise ObservationError('invalid_risk_response')
    elif result.get('illustrative_plan') is not None:
        raise ObservationError('invalid_risk_response')
    provider_codes={}
    risk=result.get('risk_status')
    if isinstance(risk,dict) and type(risk.get('provider_http_status')) is int and 400<=risk['provider_http_status']<=599:
        provider_codes['paper_provider_http_status']=risk['provider_http_status']
    if type(result.get('strategy_http_status')) is int and 400<=result['strategy_http_status']<=599:
        provider_codes['strategy_http_status']=result['strategy_http_status']
    return decision,{'shadow_action':ACTIONS[decision],'reason_codes':reasons,
        'strategy_hypothesis':signal,'last_bar_date':bar,'reference_estimate':estimate,
        'ruleset':RULESET,'risk_policy_version':'paper-risk-v1',**provider_codes}
