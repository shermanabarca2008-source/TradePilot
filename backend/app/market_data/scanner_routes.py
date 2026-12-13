"""Rutas locales del escáner. No hay integración con un bróker."""
from fastapi import APIRouter, HTTPException, Query
from app.market_data import scanner as module
from app.market_data.twelve_data import MarketDataError

router = APIRouter(prefix='/market/scanner', tags=['Market Scanner'])


@router.get('/catalog')
def catalog():
    return {'count': len(module.scanner.catalog), 'assets': [module.asdict(a) for a in module.scanner.catalog]}


@router.get('/selected')
def selected(limit: int = Query(15, ge=1, le=15)):
    return module.scanner.snapshot(limit)


@router.post('/scan')
def scan(batch_size: int = Query(5, ge=1, le=5)):
    try:
        return module.scanner.scan(batch_size)
    except MarketDataError as exc:
        raise HTTPException(status_code=exc.code, detail=str(exc)) from None
