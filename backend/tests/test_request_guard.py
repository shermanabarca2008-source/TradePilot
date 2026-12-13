import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.market_data.request_guard import RequestGuard, QuotaExceeded
from app.market_data.twelve_data import TwelveDataClient, MarketDataError


def test_cache_reuses_response(tmp_path):
    guard = RequestGuard(tmp_path / 'quota.db', clock=lambda: 100)
    calls = []
    def fetch():
        calls.append(1)
        return {'price': '10'}
    first = guard.run(('price', 'AAPL'), 60, fetch)
    first['price'] = '999'
    assert guard.run(('price', 'AAPL'), 60, fetch) == {'price': '10'}
    assert len(calls) == 1
    assert guard.stats()['daily_used'] == 1
    assert guard.stats()['cache_hits'] == 1


def test_expiry(tmp_path):
    clock = [100]
    guard = RequestGuard(tmp_path / 'quota.db', clock=lambda: clock[0])
    assert guard.run('x', 60, lambda: 1) == 1
    clock[0] += 60
    assert guard.run('x', 60, lambda: 2) == 2
    assert guard.stats()['daily_used'] == 2


def test_minute_limit(tmp_path):
    clock = [100]
    guard = RequestGuard(tmp_path / 'quota.db', minute_limit=2, clock=lambda: clock[0])
    for i in range(2):
        guard.run(i, 60, lambda: 1)
    with pytest.raises(QuotaExceeded):
        guard.run(3, 60, lambda: pytest.fail('no debe consultar'))
    assert guard.run(0, 60, lambda: pytest.fail('debe usar caché')) == 1
    clock[0] = 120
    assert guard.run(3, 60, lambda: 2) == 2


def test_daily_limit_survives_restart_and_resets_utc(tmp_path):
    clock = [86340]
    path = tmp_path / 'quota.db'
    first = RequestGuard(path, daily_limit=2, clock=lambda: clock[0])
    first.run(1, 60, lambda: 1)
    first.run(2, 60, lambda: 2)
    second = RequestGuard(path, daily_limit=2, clock=lambda: clock[0])
    assert second.stats()['daily_used'] == 2
    with pytest.raises(QuotaExceeded):
        second.run(3, 60, lambda: pytest.fail('no debe consultar'))
    clock[0] = 86400
    assert second.run(3, 60, lambda: 3) == 3
    assert second.stats()['daily_used'] == 1


def test_errors_are_not_cached(tmp_path):
    guard = RequestGuard(tmp_path / 'quota.db', clock=lambda: 100)
    def fail():
        raise RuntimeError('fallo simulado')
    with pytest.raises(RuntimeError):
        guard.run('x', 60, fail)
    assert guard.run('x', 60, lambda: 2) == 2
    assert guard.stats()['daily_used'] == 2


def test_local_usage_and_shared_cache(monkeypatch):
    monkeypatch.setenv('TWELVEDATA_API_KEY', 'test-key')
    calls = []
    def fake_get(url, **kwargs):
        calls.append(url)
        return httpx.Response(200, json={'price': '100'}, request=httpx.Request('GET', url))
    monkeypatch.setattr(httpx, 'get', fake_get)
    client = TestClient(app)
    assert client.get('/market/local-usage').json()['daily_used'] == 0
    assert client.get('/market/price?symbol=AAPL').status_code == 200
    assert TwelveDataClient().get_price('aapl')['price'] == '100'
    assert client.get('/market/local-usage').json()['cache_hits'] == 1
    assert client.get('/market/local-usage').json()['daily_used'] == 1
    assert len(calls) == 1


def test_distinct_history_parameters(monkeypatch):
    monkeypatch.setenv('TWELVEDATA_API_KEY', 'test-key')
    calls = []
    def fake_get(url, **kwargs):
        calls.append(kwargs['params'])
        return httpx.Response(200, json={'values': []}, request=httpx.Request('GET', url))
    monkeypatch.setattr(httpx, 'get', fake_get)
    client = TwelveDataClient()
    client.get_history('AAPL', '1day', 5)
    client.get_history('AAPL', '1day', 5)
    client.get_history('AAPL', '1day', 10)
    client.get_history('AAPL', '1h', 5)
    assert len(calls) == 3


def test_http_quota_error(monkeypatch, isolated_market_guard):
    monkeypatch.setenv('TWELVEDATA_API_KEY', 'test-key')
    isolated_market_guard.minute_limit = 1
    def fake_get(url, **kwargs):
        return httpx.Response(200, json={'price': '100'}, request=httpx.Request('GET', url))
    monkeypatch.setattr(httpx, 'get', fake_get)
    client = TestClient(app)
    assert client.get('/market/price?symbol=AAPL').status_code == 200
    assert client.get('/market/price?symbol=MSFT').status_code == 429
    assert client.get('/market/price?symbol=AAPL').status_code == 200


def test_reject_multiple_symbols(monkeypatch):
    monkeypatch.setenv('TWELVEDATA_API_KEY', 'test-key')
    with pytest.raises(MarketDataError) as exc:
        TwelveDataClient().get_price('AAPL,MSFT')
    assert exc.value.code == 400
