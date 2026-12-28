"""Validación independiente de la evidencia histórica de Shadow."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re
from app.market_data.scanner import CATALOG
from app.shadow.journal import LEASE_SECONDS
from app.shadow.observation import PLAN_FIELDS
from app.strategies.rules import RULESET
from app.risk.policy import (number, fmt, CAPITAL_CAP, POSITION_FRACTION,
                             RISK_FRACTION, MIN_NOTIONAL)

SOURCE_MAX_AGE = 120
REVIEW_WINDOW = 300
POLICY_VERSION = 'paper-risk-v1'
ASSETS = {a.symbol:a.category for a in CATALOG if a.category in ('stock','etf')}
ACTIVE = ('PENDING_REVIEW','ACKNOWLEDGED')
STATES = (*ACTIVE,'DISMISSED','EXPIRED','CANCELED_PAUSE','SUPERSEDED')


class ProposalError(Exception):
    def __init__(self,reason,status=409):
        super().__init__(reason)
        self.reason,self.status=reason,status


def flags():
    return {'mode':'paper','proposal_only':True,'submitted_to_broker':False,
            'order_execution_enabled':False,'live_trading_enabled':False,
            'backtest_validated':False,'risk_validated':False,
            'execution_authorized':False,'asset_tradability_verified':False,
            'fractionability_verified':False,'live_quote_verified':False,
            'push_notification_sent':False}


def dedup_key(symbol,day):
    # Es ID interno de deduplicación, NO un client_order_id del bróker.
    return sha256(f'paper-proposal-v1:{symbol}:{day}'.encode()).hexdigest()


def source_data(row,now):
    """Solo observa hechos del diario local, nunca acepta precio/tamaño del cliente."""
    if (row['state']!='RECORDED' or row['paused_at_start']!=0
            or row['decision'] not in ('LIMITS_PASS_SIMULATION','REVIEW_EXIT')):
        raise ProposalError('source_not_a_directional_review_candidate')
    start,finished=row['started_at'],row['finished_at']
    if (type(start) is not int or type(finished) is not int
            or not start<=finished<=now or finished-start>=LEASE_SECONDS
            or now-finished>SOURCE_MAX_AGE):
        raise ProposalError('source_observation_expired')
    symbol,category=row['symbol'],row['category']
    if ASSETS.get(symbol)!=category:
        raise ProposalError('source_asset_not_supported')
    try:
        payload=json.loads(row['payload'])
        if not isinstance(payload,dict):
            raise ValueError
        bar=payload['last_bar_date']
        day=date.fromisoformat(bar)
        if day.isoformat()!=bar or not 1<=(datetime.fromtimestamp(now,timezone.utc).date()-day).days<=4:
            raise ValueError
        if payload.get('ruleset')!=RULESET or payload.get('risk_policy_version')!=POLICY_VERSION:
            raise ValueError
        reasons=payload['reason_codes']
        if (not isinstance(reasons,list) or not 1<=len(reasons)<=20
                or any(not isinstance(r,str) or not re.fullmatch(r'[a-z0-9_]{1,80}',r) for r in reasons)):
            raise ValueError
        estimate=payload.get('reference_estimate')
        if row['decision']=='LIMITS_PASS_SIMULATION':
            direction='ENTRY_REVIEW'
            if (payload.get('shadow_action')!='ENTRY_CANDIDATE_REVIEW_ONLY'
                    or payload.get('strategy_hypothesis')!='BULLISH' or not isinstance(estimate,dict)):
                raise ValueError
            values={k:number(estimate[k]) for k in PLAN_FIELDS}
            if (any(v<=0 for v in values.values())
                    or not MIN_NOTIONAL<=values['notional_cap_usd']<=CAPITAL_CAP*POSITION_FRACTION
                    or values['risk_budget_usd']>CAPITAL_CAP*RISK_FRACTION
                    or values['estimated_loss_at_reference_distance_usd']>values['risk_budget_usd']):
                raise ValueError
            estimate={k:fmt(v) for k,v in values.items()}
        else:
            direction='EXIT_REVIEW'
            if (payload.get('shadow_action')!='EXIT_REVIEW_ONLY'
                    or payload.get('strategy_hypothesis')!='BEARISH' or estimate is not None):
                raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        raise ProposalError('source_observation_invalid') from None
    return {'symbol':symbol,'category':category,'bar_date':bar,'direction':direction,
            'source_event_id':row['id'],'source_finished_at':finished,
            'expires_at':finished+REVIEW_WINDOW,
            'dedup_key':dedup_key(symbol,bar),
            'evidence':{'risk_decision':row['decision'],'strategy_hypothesis':payload['strategy_hypothesis'],
                        'reason_codes':reasons,'ruleset':RULESET,'risk_policy_version':POLICY_VERSION,
                        'reference_estimate':estimate}}


def notification(proposal):
    symbol=proposal['symbol']
    evidence=proposal['evidence']
    title=f"Revisión Paper: {symbol}"
    if proposal['direction']=='ENTRY_REVIEW':
        cap=evidence['reference_estimate']['notional_cap_usd']
        body=f"Candidato experimental de entrada; límite histórico estimado USD {cap}."
    else:
        body='Revisión experimental de salida de una posición larga; cantidad no determinada.'
    return {'channel':'local_inbox','title':title,
            'body':body+' No se enviará ninguna orden.',
            'requires_review':proposal['state']=='PENDING_REVIEW',
            'delivery_status':'not_sent_to_phone'}
