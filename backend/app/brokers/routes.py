"""Rutas locales de consulta, sin operaciones financieras."""
from typing import Literal
from fastapi import APIRouter, HTTPException, Query
from .alpaca_paper import AlpacaPaperClient, PaperBrokerError

router = APIRouter(prefix='/broker/paper', tags=['Alpaca Paper Trading'])


def _read(method, **kwargs):
    try:
        return getattr(AlpacaPaperClient(), method)(**kwargs)
    except PaperBrokerError as error:
        raise HTTPException(status_code=error.code, detail=str(error)) from None


@router.get('/account')
def account():
    return _read('account')


@router.get('/positions')
def positions():
    return _read('positions')


@router.get('/orders')
def orders(status: Literal['open', 'closed', 'all'] = 'all', limit: int = Query(50, ge=1, le=50)):
    return _read('orders', status=status, limit=limit)


@router.get('/clock')
def clock():
    return _read('clock')
