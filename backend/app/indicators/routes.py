"""API local de análisis, independiente del bróker."""
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Query
from app.market_data.scanner import CATALOG
from app.market_data.twelve_data import TwelveDataClient, MarketDataError
from .calculations import normalize, series, IndicatorError

router = APIRouter(prefix='/analysis', tags=['Indicadores técnicos'])
ASSETS = {a.symbol: a.category for a in CATALOG}

@router.get('/indicators')
def indicators(
    symbol: str = Query('AAPL', min_length=1, max_length=30, pattern=r'^[A-Za-z0-9./:_-]+$'),
    points: int = Query(30, ge=1, le=60),
):
    symbol = symbol.upper()
    if symbol not in ASSETS:
        raise HTTPException(status_code=400, detail='Símbolo fuera del catálogo autorizado.')
    category = ASSETS[symbol]
    try:
        data = TwelveDataClient().get_history(symbol, '1day', 200)
        now = datetime.now(timezone.utc)
        candles = normalize(data, symbol, category, now)
        values = series(candles)
    except MarketDataError as error:
        raise HTTPException(status_code=error.code, detail=str(error)) from None
    except IndicatorError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return {
        'symbol': symbol, 'category': category, 'interval': '1day',
        'provider': 'Twelve Data', 'currency': data['meta'].get('currency'),
        'sample_size': len(candles), 'history_requested': 200,
        'last_bar_date': candles[-1].day.isoformat(), 'calculated_at_utc': now.isoformat(),
        'freshness_rule': 'approximate_calendar_days_utc_not_exchange_calendar',
        'purpose': 'descriptive_analysis_only', 'order_execution_enabled': False,
        'latest': values[-1], 'series': values[-points:],
    }
