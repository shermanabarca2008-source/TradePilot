"""API local de evaluación, sin endpoints de ejecución ni cambios de estado."""
from fastapi import APIRouter, HTTPException, Query
from app.brokers.alpaca_paper import PaperBrokerError
from app.strategies.routes import strategy, ASSETS
from .policy import flags, policy, pause
from .paper_snapshot import collect, now
from .engine import assess, age_valid, preview, decision

router = APIRouter(prefix='/risk',tags=['Control de riesgo experimental'])


def paused_report():
    return {'status':'BLOCKED','snapshot_available':False,'metrics':{},
            'block_reasons':['manual_pause']}


def read_snapshot():
    try:
        return collect(), None
    except PaperBrokerError as error:
        return None, {'status':'BLOCKED','snapshot_available':False,'metrics':{},
                      'block_reasons':['paper_broker_unavailable'],'provider_http_status':error.code}


@router.get('/policy')
def get_policy():
    return policy()


@router.get('/status')
def get_status():
    if pause():
        return {**paused_report(), **flags()}
    snapshot, error = read_snapshot()
    report = error if error is not None else assess(snapshot, now())[0]
    return {**report, **flags()}


@router.get('/preview')
def get_preview(symbol: str = Query(..., min_length=1,max_length=30,pattern=r'^[A-Za-z0-9./:_-]+$')):
    symbol = symbol.upper()
    if symbol not in ASSETS:
        raise HTTPException(400,'Símbolo fuera del catálogo autorizado.')
    base = {'symbol':symbol, 'category':ASSETS[symbol], **flags(), 'strategy_hypothesis':None}
    if pause():
        return {**base, 'risk_status':paused_report(), **decision('BLOCKED','manual_pause')}
    if ASSETS[symbol] not in ('stock','etf'):
        return {**base, **decision('BLOCKED','asset_class_not_enabled_for_risk_preview')}
    snapshot,error = read_snapshot()
    if error is not None:
        return {**base,'risk_status':error,**decision('BLOCKED',*error['block_reasons'])}
    report,internal = assess(snapshot,now())
    base['risk_status'] = report
    if report['block_reasons'] or internal is None:
        return {**base,**decision('BLOCKED',*report['block_reasons'])}
    # El motor calcula datos propios, no acepta señales/precios pasados por el usuario.
    try:
        signal = strategy(symbol=symbol,include_news=True)
    except HTTPException as exc:
        return {**base,'strategy_http_status':exc.status_code,**decision('BLOCKED','strategy_unavailable')}
    if pause():
        return {**base,**decision('BLOCKED','manual_pause')}
    if not age_valid(snapshot,now()):
        return {**base,**decision('BLOCKED','snapshot_too_old')}
    base['strategy_hypothesis'] = signal.get('hypothesis')
    base['last_bar_date'] = signal.get('last_bar_date')
    return {**base,**preview(symbol,signal,internal)}
