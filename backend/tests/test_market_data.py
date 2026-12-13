
import httpx
import pytest

from fastapi.testclient import TestClient

from app.main import app
from app.market_data.twelve_data import (
    TwelveDataClient,
    MarketDataError
)


def test_get_price(monkeypatch):

    monkeypatch.setenv(
        "TWELVEDATA_API_KEY",
        "test-key"
    )

    def fake_get(url, **kwargs):
        assert kwargs["params"]["symbol"] == "AAPL"
        assert kwargs["headers"]["Authorization"] == (
            "apikey test-key"
        )

        return httpx.Response(
            200,
            json={"price": "100.00"},
            request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx, "get", fake_get)

    client = TwelveDataClient()
    result = client.get_price("AAPL")

    assert result["symbol"] == "AAPL"
    assert result["price"] == "100.00"


def test_missing_api_key(monkeypatch):

    monkeypatch.delenv(
        "TWELVEDATA_API_KEY",
        raising=False
    )

    with pytest.raises(MarketDataError):
        TwelveDataClient()


def test_rate_limit(monkeypatch):

    monkeypatch.setenv(
        "TWELVEDATA_API_KEY",
        "test-key"
    )

    def fake_get(url, **kwargs):
        return httpx.Response(
            429,
            request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx, "get", fake_get)

    client = TwelveDataClient()

    with pytest.raises(MarketDataError) as error:
        client.get_price("AAPL")

    assert error.value.code == 429


def test_market_price_endpoint(monkeypatch):

    monkeypatch.setenv(
        "TWELVEDATA_API_KEY",
        "test-key"
    )

    def fake_get(url, **kwargs):
        return httpx.Response(
            200,
            json={"price": "100.00"},
            request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx, "get", fake_get)

    client = TestClient(app)

    response = client.get(
        "/market/price?symbol=AAPL"
    )

    assert response.status_code == 200
    assert response.json()["price"] == "100.00"


def test_invalid_outputsize():

    client = TestClient(app)

    response = client.get(
        "/market/history?outputsize=1000"
    )

    assert response.status_code == 422
