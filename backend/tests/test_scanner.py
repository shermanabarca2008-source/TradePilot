from datetime import datetime, timezone, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.market_data import scanner as mod
from app.market_data.scanner import Asset, CATALOG, MarketScanner, analyze, InvalidHistory
from app.market_data.twelve_data import MarketDataError

NOW = datetime(2026, 12, 13, 3, tzinfo=timezone.utc)


def history(symbol='AAPL', age=1, volume='50000'):
    rows = []
    for i in range(30):
        day = NOW.date()-timedelta(days=30-i+age-1)
        p = 100+i+(-1)**i
        rows.append({'datetime': day.isoformat(), 'open': str(p), 'close': str(p),
                     'high': str(p+1), 'low': str(p-1), 'volume': volume})
    return {'meta': {'symbol': symbol, 'interval': '1day', 'currency': 'USD'}, 'values': rows}


class FakeClient:
    def get_history(self, symbol, interval, outputsize):
        assert (interval, outputsize) == ('1day', 30)
        return history(symbol)


def make_scanner(**kwargs):
    return MarketScanner(client_factory=FakeClient, clock=lambda: NOW, **kwargs)


def test_catalog():
    assert len(CATALOG) == len({a.symbol for a in CATALOG}) == 50
    assert {a.category for a in CATALOG} == {'stock','etf','crypto','forex'}


def test_rotation_and_ranking():
    scan = make_scanner()
    first = scan.scan(5)
    assert len(first['evaluated']) == 5 and first['next_offset'] == 5
    second = scan.scan(5)
    assert second['eligible_count'] == 10 and second['next_offset'] == 10
    assert not ({r['symbol'] for r in first['evaluated']} & {r['symbol'] for r in second['evaluated']})
    scan.scan(5)
    scan.scan(5)
    assert len(scan.snapshot()['selected']) == 15
    scores = [r['score'] for r in scan.snapshot()['selected']]
    assert scores == sorted(scores, reverse=True)


def test_today_excluded_and_sorted():
    data = history()
    row = dict(data['values'][-1], datetime=NOW.date().isoformat(), close='99999')
    data['values'].append(row)
    data['values'].reverse()
    assert analyze(Asset('AAPL','stock'), data, NOW)['last_closed_date'] == '2026-12-12'


@pytest.mark.parametrize('defect', ['stale','missing','duplicate','nan','low_volume','mismatch','gap'])
def test_bad_data(defect):
    data = history(age=8 if defect=='stale' else 1)
    if defect=='missing': data['values'] = data['values'][-10:]
    if defect=='duplicate': data['values'].append(data['values'][-1])
    if defect=='nan': data['values'][-1]['close'] = 'NaN'
    if defect=='low_volume': data = history(volume='1')
    if defect=='mismatch': data['meta']['symbol'] = 'MSFT'
    if defect=='gap': del data['values'][-8:-3]
    with pytest.raises(InvalidHistory): analyze(Asset('AAPL','stock'), data, NOW)


def test_forex_without_volume():
    data = history('EUR/USD')
    for row in data['values']: row.pop('volume')
    assert analyze(Asset('EUR/USD','forex'), data, NOW)['median_turnover_usd'] is None


def test_quota_pauses_without_advancing():
    class Limited(FakeClient):
        def get_history(self, symbol, interval, outputsize):
            if symbol=='SPY': raise MarketDataError('Cuota',429)
            return super().get_history(symbol, interval, outputsize)
    scan = MarketScanner(client_factory=Limited, clock=lambda: NOW)
    result = scan.scan(5)
    assert len(result['evaluated'])==1 and result['next_offset']==1
    assert result['paused']['code']==429
    scan.client_factory = FakeClient
    assert scan.scan(1)['evaluated'][0]['symbol']=='SPY'


def test_expired_results():
    clock = [NOW]
    scan = MarketScanner(client_factory=FakeClient, clock=lambda: clock[0])
    scan.scan(1)
    clock[0] += timedelta(hours=24)
    assert scan.snapshot()['eligible_count']==0


def test_routes_and_real_guard_simulated_provider(monkeypatch, isolated_market_guard):
    monkeypatch.setenv('TWELVEDATA_API_KEY','test-key')
    scan = MarketScanner(clock=lambda: NOW)
    monkeypatch.setattr(mod,'scanner',scan)
    calls=[]
    def fake_get(url, **kwargs):
        calls.append(kwargs['params']['symbol'])
        return httpx.Response(200,json=history(calls[-1]),request=httpx.Request('GET',url))
    monkeypatch.setattr(httpx,'get',fake_get)
    client=TestClient(app)
    assert client.get('/market/scanner/catalog').json()['count']==50
    assert client.get('/market/scanner/selected').json()['selected']==[]
    assert calls==[]
    assert client.post('/market/scanner/scan?batch_size=6').status_code==422
    result=client.post('/market/scanner/scan?batch_size=5').json()
    assert len(result['evaluated'])==5 and result['orders_enabled'] is False
    assert isolated_market_guard.stats()['daily_used']==5
    assert client.get('/market/scanner/selected?limit=2').json()['eligible_count']==5
    assert len(calls)==5
    result=client.post('/market/scanner/scan?batch_size=5').json()
    assert len(result['evaluated'])==1 and result['paused']['code']==429
    assert isolated_market_guard.stats()['daily_used']==6
