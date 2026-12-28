"""Operaciones de consulta. Ninguna ruta crea una orden o permiso de ejecución."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import sqlite3
from fastapi import APIRouter, HTTPException, Query
from app.paper_proposals.model import ASSETS,ProposalError
from app.paper_proposals.store import ProposalStore
from app.risk.policy import pause, MAX_SNAPSHOT_SECONDS
from app.risk.paper_snapshot import collect
from app.risk.engine import assess,preview,utc
from app.brokers.alpaca_paper import PaperBrokerError
from app.strategies.routes import strategy
from app.market_data.request_guard import RequestGuard,QuotaExceeded
from .client import PaperReadClient,ReadError
from .checks import (CheckError,flags,blocked,asset_info,asset_eligible,quote_info,
    reconciliation_id,order_observation,entry_size,exit_size,MAX_QUOTE_AGE,
    MAX_SPREAD_PCT,MAX_DRIFT_PCT,MIN_CLOSE_SECONDS)

router=APIRouter(prefix='/paper/preflight',tags=['Validación operativa Paper'])
BASE=Path(__file__).resolve().parents[2]
proposals=ProposalStore(BASE/'data'/'shadow_evaluations.sqlite3')
# Cuota por operación local, no por crédito facturado. TTL cero: no reutiliza cotizaciones.
guard=RequestGuard(BASE/'data'/'paper_preflight_credits.sqlite3',minute_limit=2,daily_limit=24,max_entries=4)


def now():
    return datetime.now(timezone.utc)


def local(call,*args):
    try:
        return call(*args)
    except ProposalError as exc:
        raise HTTPException(exc.status,exc.reason) from None
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,ArithmeticError):
        raise HTTPException(503,'preflight_store_unavailable') from None


def guarded(key,action):
    try:
        return guard.run(key,0,action)
    except QuotaExceeded as exc:
        raise HTTPException(429,str(exc)) from None
    except (sqlite3.Error,OSError):
        raise HTTPException(503,'preflight_quota_store_unavailable') from None


def provider_block(exc,**info):
    if isinstance(exc,ReadError):
        return blocked(exc.reason,provider_http_status=exc.status,**info)
    return blocked('paper_snapshot_unavailable',snapshot_backend_status=exc.code,**info)


def check_proposal(p):
    return (isinstance(p,dict) and p.get('state')=='ACKNOWLEDGED'
            and p.get('mode')=='paper' and p.get('symbol') in ASSETS
            and p.get('direction') in ('ENTRY_REVIEW','EXIT_REVIEW')
            and all(p.get(key) is False for key in ('execution_authorized','submitted_to_broker',
                'order_execution_enabled','live_trading_enabled','risk_validated','backtest_validated')))


@router.get('/status')
def status():
    return {'feed':'iex','quote_max_age_seconds':MAX_QUOTE_AGE,
            'max_spread_pct':str(MAX_SPREAD_PCT),'max_price_drift_pct':str(MAX_DRIFT_PCT),
            'min_seconds_before_market_close':MIN_CLOSE_SECONDS,'paused':pause(),
            'local_operation_budget':local(guard.stats),**flags()}


@router.get('/instrument')
def instrument(symbol:str=Query(...,min_length=1,max_length=30)):
    symbol=symbol.upper()
    if symbol not in ASSETS:
        raise HTTPException(400,'unsupported_asset')
    if pause():
        return blocked('manual_pause',symbol=symbol)
    def run():
        try:
            client=PaperReadClient()
            asset=asset_info(client.asset(symbol),symbol)
            if not asset_eligible(asset):
                return blocked('asset_not_active_or_tradable',symbol=symbol,asset=asset)
            quote=quote_info(client.quote(symbol),symbol,now())
        except ReadError as exc:
            return provider_block(exc,symbol=symbol)
        except CheckError as exc:
            return blocked(exc.reason,symbol=symbol)
        info={'symbol':symbol,'asset':asset,'quote':quote,'market_session_verified':False}
        if quote['block_reasons']:
            return blocked(*quote['block_reasons'],**info)
        return {'status':'INSTRUMENT_CHECKS_PASS','reasons':[],**info,**flags()}
    return guarded(('instrument',symbol),run)


@router.get('/reconcile')
def reconcile(proposal_id:int=Query(...,ge=1)):
    # Se permite consultar incluso en pausa; no crea ni cancela órdenes.
    p=local(proposals.get,proposal_id,pause())
    def run():
        try:
            client_id=reconciliation_id(p)
            raw=PaperReadClient().order_lookup(client_id)
            observed=order_observation(raw,client_id,p['symbol'])
            return {'proposal_id':proposal_id,'symbol':p['symbol'],'reconciliation':observed,
                    'lookup_is_not_authorization':True,**flags()}
        except ReadError as exc:
            return provider_block(exc,proposal_id=proposal_id)
        except CheckError as exc:
            return blocked(exc.reason,proposal_id=proposal_id)
    return guarded(('reconcile',proposal_id),run)


@router.post('/check')
def check(proposal_id:int=Query(...,ge=1)):
    paused=pause()
    p=local(proposals.get,proposal_id,paused)
    meta={'proposal_id':proposal_id,'symbol':p['symbol']}
    if paused:
        return blocked('manual_pause',**meta)
    if not check_proposal(p):
        return blocked('proposal_not_acknowledged_or_expired',**meta)

    def run():
        if pause():
            return blocked('manual_pause',**meta)
        # Releer estado antes de iniciar proveedores (la reserva de cuota pudo esperar).
        initial=local(proposals.get,proposal_id,pause())
        if not check_proposal(initial) or initial['dedup_key']!=p['dedup_key']:
            return blocked('proposal_changed_or_expired',**meta)
        try:
            snapshot=collect()
        except PaperBrokerError as exc:
            return provider_block(exc,**meta)
        report,internal=assess(snapshot,now())
        if report['block_reasons'] or internal is None:
            return blocked(*(report['block_reasons'] or ['risk_state_unverified']),**meta)
        try:
            signal=strategy(symbol=p['symbol'],include_news=True)
        except HTTPException as exc:
            return blocked('strategy_unavailable',strategy_http_status=exc.status_code,**meta)
        if not isinstance(signal,dict) or signal.get('last_bar_date')!=p['bar_date']:
            return blocked('strategy_bar_changed_or_unverified',**meta)
        fresh=preview(p['symbol'],signal,internal)
        expected='LIMITS_PASS_SIMULATION' if p['direction']=='ENTRY_REVIEW' else 'REVIEW_EXIT'
        if fresh['decision']!=expected:
            return blocked('fresh_risk_or_signal_disagrees',fresh_risk_reasons=fresh['reasons'],**meta)
        try:
            client=PaperReadClient()
            asset=asset_info(client.asset(p['symbol']),p['symbol'])
            if not asset_eligible(asset):
                return blocked('asset_not_active_or_tradable',asset=asset,**meta)
            client_id=reconciliation_id(p)
            observed=order_observation(client.order_lookup(client_id),client_id,p['symbol'])
            if observed['broker_order_observed']:
                return blocked('broker_order_id_already_observed',reconciliation=observed,**meta)
            # Cotización al final para minimizar su edad.
            quote=quote_info(client.quote(p['symbol']),p['symbol'],now())
            if quote['block_reasons']:
                return blocked(*quote['block_reasons'],asset=asset,quote=quote,**meta)
            finished=now()
            report,internal=assess(snapshot,finished)
            if report['block_reasons'] or internal is None:
                return blocked(*(report['block_reasons'] or ['risk_state_unverified']),**meta)
            deadline=utc(snapshot['clock'].get('next_close'))
            if deadline is None or (deadline-finished).total_seconds()<MIN_CLOSE_SECONDS:
                return blocked('market_close_too_near_or_unverified',**meta)
            if p['direction']=='ENTRY_REVIEW':
                sizing=entry_size(p,signal,internal,fresh['illustrative_plan'],asset,quote)
            else:
                sizing=exit_size(p['symbol'],internal,asset,quote)
        except ReadError as exc:
            return provider_block(exc,**meta)
        except CheckError as exc:
            return blocked(exc.reason,**meta)
        # La última lectura local vuelve a aplicar expiración, pausa y superación.
        latest=local(proposals.get,proposal_id,pause())
        final=now()
        if not check_proposal(latest) or latest['dedup_key']!=p['dedup_key'] or pause():
            return blocked('proposal_changed_or_expired',**meta)
        expiry=utc(latest.get('expires_at_utc'))
        quote_time=utc(quote['timestamp_utc'])
        if expiry is None or quote_time is None:
            return blocked('preflight_data_expired',**meta)
        valid_until=min(snapshot['started_at']+timedelta(seconds=MAX_SNAPSHOT_SECONDS),
                        quote_time+timedelta(seconds=MAX_QUOTE_AGE),expiry,
                        deadline-timedelta(seconds=MIN_CLOSE_SECONDS))
        if final>=valid_until or final<quote_time:
            return blocked('preflight_data_expired',**meta)
        return {'status':'CHECKS_PASS_REVIEW_ONLY','reasons':[],**meta,'asset':asset,'quote':quote,
                'reconciliation':observed,'sizing_estimate':sizing,
                'fresh_strategy_hypothesis':signal['hypothesis'],'last_bar_date':p['bar_date'],
                'checked_at_utc':final.isoformat(),'diagnostic_valid_until_utc':valid_until.isoformat(),
                'market_session_verified':True,**flags()}
    return guarded(('check',proposal_id),run)
