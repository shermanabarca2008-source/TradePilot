"""Consulta local, un solo histórico compartido; sin Alpaca ni noticias."""
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Query
from app.indicators.calculations import normalize, IndicatorError
from app.market_data.scanner import CATALOG
from app.market_data.twelve_data import TwelveDataClient, MarketDataError
from .engine import Costs, run_backtest, BacktestError

router = APIRouter(prefix='/backtest',tags=['Backtesting experimental'])
ASSETS = {a.symbol:a.category for a in CATALOG}


@router.get('/run')
def backtest(symbol: str = Query(..., min_length=1,max_length=30,pattern=r'^[A-Za-z0-9./:_-]+$'),
             fee_bps: int = Query(5,ge=0,le=100),
             slippage_bps: int = Query(10,ge=0,le=100),
             details: bool = Query(False)):
    symbol = symbol.upper()
    if ASSETS.get(symbol) not in ('stock','etf'):
        raise HTTPException(400,'Backtesting disponible solo para acciones y ETF del catálogo.')
    try:
        raw = TwelveDataClient().get_history(symbol,'1day',200)
        candles = normalize(raw,symbol,ASSETS[symbol],datetime.now(timezone.utc))
        out = run_backtest(candles,Costs(fee_bps,slippage_bps),details)
    except MarketDataError as exc:
        raise HTTPException(exc.code,str(exc)) from None
    except (IndicatorError, BacktestError) as exc:
        raise HTTPException(422,str(exc)) from None
    return {'symbol':symbol,'category':ASSETS[symbol],'currency':'USD','interval':'1day',
            'provider':'Twelve Data','first_bar_date':candles[0].day.isoformat(),
            'last_bar_date':candles[-1].day.isoformat(),
            'generated_at_utc':datetime.now(timezone.utc).isoformat(),**out}
