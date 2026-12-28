"""Un análisis por consulta: no escanea ni ejecuta órdenes."""
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Query
from app.market_data import scanner
from app.market_data.twelve_data import TwelveDataClient, MarketDataError
from app.indicators.calculations import normalize, series, IndicatorError
from app.news.market_news import MarketNewsClient, NewsError
from .rules import RULESET, evaluate, combine
from .news_context import summarize, unavailable

router = APIRouter(prefix='/analysis', tags=['Motor de estrategias experimental'])
ASSETS = {a.symbol: a.category for a in scanner.CATALOG}


@router.get('/strategy')
def strategy(
    symbol: str | None = Query(None, min_length=1, max_length=30, pattern=r'^[A-Za-z0-9./:_-]+$'),
    include_news: bool = Query(True),
):
    if symbol is not None:
        symbol = symbol.upper()
        if symbol not in ASSETS:
            raise HTTPException(400, 'Símbolo fuera del catálogo autorizado.')
    snapshot = scanner.scanner.snapshot(15)
    selected = snapshot['selected']
    if symbol is None:
        if not selected:
            raise HTTPException(409, 'No hay candidatos recientes. Ejecuta el Market Scanner o indica un símbolo.')
        symbol = selected[0]['symbol']
        selection = 'scanner_top'
    else:
        selection = 'manual'
    category = ASSETS[symbol]
    rank = next((i for i, row in enumerate(selected, 1) if row['symbol'] == symbol), None)
    try:
        data = TwelveDataClient().get_history(symbol, '1day', 200)
        market_time = datetime.now(timezone.utc)
        candles = normalize(data, symbol, category, market_time)
        points = series(candles)
    except MarketDataError as exc:
        raise HTTPException(exc.code, str(exc)) from None
    except IndicatorError as exc:
        raise HTTPException(422, str(exc)) from None
    technical = evaluate(points[-2], points[-1])
    if not include_news:
        context = unavailable('disabled')
    elif category not in ('stock', 'etf'):
        # El cliente existente solo admite asociación por ticker para estas categorías.
        context = unavailable('symbol_news_not_supported')
    else:
        try:
            payload = MarketNewsClient().latest('stocks', symbol, 10)
        except NewsError as exc:
            context = unavailable('provider_unavailable', provider_http_status=exc.code)
        else:
            context = summarize(payload, symbol, datetime.now(timezone.utc))
    signal, reason = combine(technical, context)
    return {
        'symbol': symbol, 'category': category, 'selection': selection,
        'scanner_rank': rank, 'scanner_score': selected[rank-1]['score'] if rank else None,
        'ruleset': RULESET, 'interval': '1day', 'price_provider': 'Twelve Data',
        'last_bar_date': candles[-1].day.isoformat(),
        'calculated_at_utc': datetime.now(timezone.utc).isoformat(),
        'sample_size': len(candles), 'latest_indicators': points[-1],
        **technical, 'news_context': context, 'hypothesis': signal, 'hypothesis_reason': reason,
        'purpose': 'research_only_not_an_order', 'mode': 'paper',
        'backtest_validated': False, 'risk_validated': False,
        'order_execution_enabled': False, 'live_trading_enabled': False,
    }
