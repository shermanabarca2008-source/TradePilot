import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.brokers.alpaca_paper import AlpacaPaperClient, PaperBrokerError


@pytest.fixture(autouse=True)
def credentials(monkeypatch):
    monkeypatch.setenv('ALPACA_PAPER_KEY_ID', 'test-id')
    monkeypatch.setenv('ALPACA_PAPER_SECRET_KEY', 'test-secret')
    def blocked(*args, **kwargs):
        raise AssertionError('No se permiten consultas externas en estas pruebas')
    monkeypatch.setattr(httpx, 'get', blocked)


def fake(monkeypatch, data=None, status=200):
    calls = []
    def get(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(status, json=data, request=httpx.Request('GET', url))
    monkeypatch.setattr(httpx, 'get', get)
    return calls


def account_data(**kw):
    return dict(status='ACTIVE', currency='USD', cash='300', equity='300', buying_power='600', account_number='private', **kw)


def test_account_and_fixed_paper_host(monkeypatch):
    monkeypatch.setenv('APCA_API_BASE_URL', 'https://api.alpaca.markets')
    calls = fake(monkeypatch, account_data())
    result = AlpacaPaperClient().account()
    assert result['cash'] == '300' and result['cash_matches_initial_target']
    assert result['initial_balance_verified'] is False
    assert result['read_only'] and not result['live_trading_enabled']
    assert 'account_number' not in result and 'test-secret' not in str(result)
    url, kw = calls[0]
    assert url == 'https://paper-api.alpaca.markets/v2/account'
    assert kw['headers']['APCA-API-KEY-ID'] == 'test-id'
    assert kw['headers']['APCA-API-SECRET-KEY'] == 'test-secret'
    assert kw['follow_redirects'] is False


def test_missing_credentials(monkeypatch):
    monkeypatch.delenv('ALPACA_PAPER_SECRET_KEY')
    with pytest.raises(PaperBrokerError) as exc:
        AlpacaPaperClient()
    assert exc.value.code == 503


def test_balance_not_target(monkeypatch):
    data = account_data(); data['cash'] = '100000'; data['equity'] = '100000'
    fake(monkeypatch, data)
    assert AlpacaPaperClient().account()['cash_matches_initial_target'] is False


def test_invalid_money(monkeypatch):
    data = account_data(); data['equity'] = 'NaN'
    fake(monkeypatch, data)
    with pytest.raises(PaperBrokerError):
        AlpacaPaperClient().account()


@pytest.mark.parametrize('status,code', [(401,502),(403,502),(429,429),(302,502)])
def test_http_errors(monkeypatch, status, code):
    fake(monkeypatch, {'message':'test-secret'}, status)
    with pytest.raises(PaperBrokerError) as exc:
        AlpacaPaperClient().account()
    assert exc.value.code == code and 'test-secret' not in str(exc.value)


def test_timeout(monkeypatch):
    def timeout(*a, **kw): raise httpx.ReadTimeout('test-secret')
    monkeypatch.setattr(httpx, 'get', timeout)
    with pytest.raises(PaperBrokerError) as exc:
        AlpacaPaperClient().account()
    assert exc.value.code == 504


def test_positions_empty(monkeypatch):
    fake(monkeypatch, [])
    assert AlpacaPaperClient().positions()['positions'] == []


def test_positions_projection(monkeypatch):
    fake(monkeypatch, [{'symbol':'AAPL','qty':'0.5','secret':'private'}])
    result = AlpacaPaperClient().positions()
    assert result['count'] == 1 and result['positions'][0]['qty'] == '0.5'
    assert 'secret' not in result['positions'][0]


def test_orders(monkeypatch):
    calls = fake(monkeypatch, [{'symbol':'AAPL','status':'partially_filled','filled_qty':'0.1'}])
    assert AlpacaPaperClient().orders('closed', 10)['orders'][0]['status'] == 'partially_filled'
    assert calls[0][1]['params']['limit'] == 10 and calls[0][1]['params']['status'] == 'closed'


def test_clock(monkeypatch):
    fake(monkeypatch, dict(is_open=False, timestamp='2026-12-13T12:00:00Z', next_open='2026-12-14T14:30:00Z', next_close='2026-12-14T21:00:00Z'))
    assert AlpacaPaperClient().clock()['is_open'] is False


def test_bad_response(monkeypatch):
    fake(monkeypatch, {'positions': []})
    with pytest.raises(PaperBrokerError): AlpacaPaperClient().positions()


def test_endpoint(monkeypatch):
    fake(monkeypatch, account_data())
    response = TestClient(app).get('/broker/paper/account')
    assert response.status_code == 200 and response.json()['read_only']


def test_validation_and_no_order_submission():
    client = TestClient(app)
    assert client.get('/broker/paper/orders?limit=51').status_code == 422
    assert client.get('/broker/paper/orders?status=invalid').status_code == 422
    assert client.post('/broker/paper/orders', json={'symbol':'AAPL'}).status_code == 405
    assert client.delete('/broker/paper/positions').status_code == 405
    assert all(not (getattr(r, 'path', '').startswith('/broker/paper') and set(getattr(r, 'methods', [])) - {'GET'}) for r in app.routes)
