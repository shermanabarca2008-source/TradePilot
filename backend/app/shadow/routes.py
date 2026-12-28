"""Registro manual/periodico iniciado por el usuario. No hay tareas ocultas ni órdenes."""
from pathlib import Path
import sqlite3
from fastapi import APIRouter, HTTPException, Query
from app.market_data import scanner
from app.risk.policy import pause
from app.risk.routes import get_preview
from .journal import ShadowJournal, JournalError, flags
from .observation import project, failure, ObservationError

router=APIRouter(prefix='/shadow',tags=['Monitoreo modo sombra'])
ASSETS={a.symbol:a.category for a in scanner.CATALOG if a.category in ('stock','etf')}
journal=ShadowJournal(Path(__file__).resolve().parents[2]/'data'/'shadow_evaluations.sqlite3')


def storage(call,*args,**kwargs):
    try:
        return call(*args,**kwargs)
    except JournalError as exc:
        raise HTTPException(exc.status,detail=exc.reason) from None
    except (sqlite3.Error,OSError,ValueError,TypeError):
        raise HTTPException(503,detail='shadow_journal_unavailable') from None


def validate_symbol(symbol):
    symbol=symbol.upper()
    if symbol not in ASSETS:
        raise HTTPException(400,detail='Símbolo no habilitado para modo sombra.')
    return symbol


@router.get('/status')
def status():
    return {**storage(journal.stats),'paused':pause(),
            'scheduler_enabled_in_backend':False,**flags()}


@router.get('/events')
def events(limit:int=Query(20,ge=1,le=100),symbol:str|None=Query(None,min_length=1,max_length=30),
           before_id:int|None=Query(None,ge=1)):
    if symbol is not None:
        symbol=validate_symbol(symbol)
    return {**storage(journal.events,limit,symbol,before_id),**flags()}


@router.post('/evaluate')
def evaluate(symbol:str|None=Query(None,min_length=1,max_length=30,pattern=r'^[A-Za-z0-9./:_-]+$')):
    if symbol is None:
        candidates=scanner.scanner.snapshot(15)['selected']
        symbol=next((c['symbol'] for c in candidates if c['symbol'] in ASSETS),None)
        if symbol is None:
            raise HTTPException(409,detail='no_recent_stock_or_etf_candidate')
        selection='scanner'
    else:
        symbol=validate_symbol(symbol)
        selection='manual'
    category=ASSETS[symbol]
    event,fresh=storage(journal.reserve,symbol,category,selection,pause())
    paused_without_preview=fresh and (event['paused_at_start'] or pause())
    if paused_without_preview:
        event=storage(journal.finish,event['id'],'BLOCKED',failure('manual_pause'))
    elif fresh:
        try:
            # Reutiliza exclusivamente la previsualización existente.
            result=get_preview(symbol=symbol)
            observed,payload=project(symbol,category,result)
        except (HTTPException,ObservationError):
            event=storage(journal.finish,event['id'],'BLOCKED',failure('risk_evaluation_unavailable_or_invalid'),True)
        except Exception:
            # No revelar secretos ni datos de proveedores. El fallo no habilita una acción.
            event=storage(journal.finish,event['id'],'BLOCKED',failure('risk_evaluation_failed'),True)
        else:
            event=storage(journal.finish,event['id'],observed,payload)
    return {'recorded_now':fresh,'evaluated_now':fresh and not paused_without_preview and event['state']=='RECORDED',
            'reused_historical_observation':not fresh,
            'paused_now':pause(),'event':event,
            'observation_is_order_authorization':False,**flags()}
