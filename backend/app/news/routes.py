"""Rutas locales de noticias."""
from typing import Literal
from fastapi import APIRouter, HTTPException, Query
from app.news.market_news import MarketNewsClient, NewsError, local_usage

router = APIRouter(prefix='/news', tags=['Noticias financieras'])

@router.get('/latest')
def latest(category: Literal['stocks','crypto','forex','macro'] = 'stocks',
           tickers: str = Query('', max_length=320), limit: int = Query(10, ge=1, le=30)):
    try:
        return MarketNewsClient().latest(category, tickers, limit)
    except NewsError as exc:
        raise HTTPException(status_code=exc.code, detail=str(exc)) from None

@router.get('/local-usage')
def usage():
    try:
        return local_usage()
    except NewsError as exc:
        raise HTTPException(status_code=exc.code, detail=str(exc)) from None
