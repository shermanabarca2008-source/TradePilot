
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from app.market_data.twelve_data import (
    TwelveDataClient,
    MarketDataError
)


router = APIRouter(
    prefix="/market",
    tags=["Mercados financieros"]
)


@router.get("/price")
def get_price(
    symbol: str = Query(
        default="AAPL",
        min_length=1,
        max_length=30,
        pattern=r"^[A-Za-z0-9./:_-]+$"
    )
):
    try:
        client = TwelveDataClient()
        return client.get_price(symbol)

    except MarketDataError as error:
        raise HTTPException(
            status_code=error.code,
            detail=str(error)
        ) from None


@router.get("/history")
def get_history(
    symbol: str = Query(
        default="AAPL",
        min_length=1,
        max_length=30,
        pattern=r"^[A-Za-z0-9./:_-]+$"
    ),
    interval: Literal[
        "1min", "5min", "15min", "30min",
        "1h", "4h", "1day", "1week", "1month"
    ] = "1day",
    outputsize: int = Query(
        default=100,
        ge=1,
        le=500
    )
):
    try:
        client = TwelveDataClient()

        return client.get_history(
            symbol,
            interval,
            outputsize
        )

    except MarketDataError as error:
        raise HTTPException(
            status_code=error.code,
            detail=str(error)
        ) from None


@router.get("/usage")
def get_usage():
    try:
        client = TwelveDataClient()
        return client.get_usage()

    except MarketDataError as error:
        raise HTTPException(
            status_code=error.code,
            detail=str(error)
        ) from None
