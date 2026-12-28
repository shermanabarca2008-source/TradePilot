"""Incluye pruebas analíticas y de integración sin consultar proveedores."""
from datetime import date, datetime, timezone, timedelta
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient

from app.main import app
from app.indicators.calculations import Candle, normalize, series, ema, sma, rsi, atr, macd, IndicatorError
from app.market_data.request_guard import RequestGuard
from app.market_data.twelve_data import MarketDataError
from app.market_data import twelve_data

NOW = datetime(2026,12,27,20,tzinfo=timezone.utc)

def history(symbol='AAPL', n=100, age=1):
    rows=[]
    for i in range(n):
        day = NOW.date()-timedelta(days=n-i+age-1)
        p=100+i
        rows.append({'datetime':day.isoformat(),'open':p,'close':p,'high':p+1,'low':p-1,'volume':1000})
    return {'meta':{'symbol':symbol,'interval':'1day','currency':'USD'},'values':rows}

class IndicatorsTests(unittest.TestCase):
    def test_sma(self):
        self.assertEqual(sma([1,2,3,4],3), [None,None,2,3])

    def test_ema_seed_and_recursion(self):
        self.assertEqual(ema([1,2,3,6],3), [None,None,2,4])

    def test_rsi_increasing(self):
        self.assertEqual(rsi(list(range(1,30)))[-1],100)

    def test_rsi_decreasing(self):
        self.assertEqual(rsi(list(range(30,1,-1)))[-1],0)

    def test_rsi_constant(self):
        self.assertEqual(rsi([100]*30)[-1],50)

    def test_rsi_wilder_update(self):
        # 14 gains of 1, followed by a single loss of 2.
        values=list(range(100,115))+[112]
        self.assertAlmostEqual(rsi(values)[-1], 100-100/(1+13/2))

    def test_atr_gap(self):
        candles=[Candle(date(2026,1,1),10,11,9,10,None),
                 Candle(date(2026,1,2),15,16,14,15,None),
                 Candle(date(2026,1,3),16,17,15,16,None)]
        self.assertEqual(atr(candles,2),[None,None,4])

    def test_macd_linear(self):
        line,signal,hist=macd(list(range(1,101)))
        self.assertAlmostEqual(line[-1],7)
        self.assertAlmostEqual(signal[-1],7)
        self.assertAlmostEqual(hist[-1],0)
        self.assertIsNone(signal[32])
        self.assertIsNotNone(signal[33])

    def test_flat_bollinger(self):
        candles=[Candle(date(2026,1,1)+timedelta(days=i),10,10,10,10,100) for i in range(60)]
        result=series(candles)[-1]
        self.assertEqual(result['bollinger_upper'],10)
        self.assertEqual(result['bollinger_lower'],10)
        self.assertEqual(result['relative_volume20'],1)

    def test_levels_exclude_current(self):
        result=series(normalize(history(),'AAPL','stock',NOW))[-1]
        self.assertEqual(result['resistance20'],199)
        self.assertEqual(result['support20'],178)
        self.assertEqual(result['relative_volume20'],1)

    def test_no_future_leakage(self):
        candles=normalize(history(),'AAPL','stock',NOW)
        self.assertEqual(series(candles[:80]),series(candles)[:80])

    def test_forex_volume_unknown(self):
        candles=normalize(history('EUR/USD'),'EUR/USD','forex',NOW)
        self.assertIsNone(series(candles)[-1]['relative_volume20'])

    def test_zero_volume_baseline(self):
        data=history()
        for row in data['values']: row['volume']=0
        self.assertIsNone(series(normalize(data,'AAPL','stock',NOW))[-1]['relative_volume20'])

    def test_today_excluded_and_sorted(self):
        data=history()
        data['values'].append(dict(data['values'][-1],datetime=NOW.date().isoformat(),close='bad'))
        data['values'].reverse()
        candles=normalize(data,'AAPL','stock',NOW)
        self.assertEqual(len(candles),100)
        self.assertEqual(candles[-1].day,NOW.date()-timedelta(days=1))

    def test_reject_invalid(self):
        cases=('short','stale','duplicate','nan','wrong_symbol','bad_ohlc','future','gap','wrong_interval','bad_volume','wrong_currency')
        for case in cases:
            with self.subTest(case=case):
                data=history(n=59 if case=='short' else 100,age=9 if case=='stale' else 1)
                if case=='duplicate': data['values'].append(data['values'][-1])
                if case=='nan': data['values'][-1]['close']='NaN'
                if case=='wrong_symbol': data['meta']['symbol']='MSFT'
                if case=='bad_ohlc': data['values'][-1]['high']=1
                if case=='future': data['values'][-1]['datetime']='2999-01-01'
                if case=='gap': del data['values'][30:40]
                if case=='wrong_interval': data['meta']['interval']='1h'
                if case=='bad_volume': data['values'][-1]['volume']=-1
                if case=='wrong_currency': data['meta']['currency']='EUR'
                with self.assertRaises(IndicatorError):
                    normalize(data,'AAPL','stock',NOW)

    def test_endpoint_guard_and_cache(self):
        # Ajustar fechas a la fecha del sistema: no depender de fechas de ejecución.
        from datetime import datetime as dt
        payload=history()
        delta=dt.now(timezone.utc).date()-NOW.date()
        for row in payload['values']:
            row['datetime']=(date.fromisoformat(row['datetime'])+delta).isoformat()
        with TemporaryDirectory() as temp:
            guard=RequestGuard(Path(temp)/'test.sqlite3',clock=lambda:100)
            response=httpx.Response(200,json=payload,request=httpx.Request('GET','https://api.twelvedata.com/time_series'))
            with patch.dict('os.environ',{'TWELVEDATA_API_KEY':'test-only'}), patch.object(twelve_data,'guard',guard), patch.object(httpx,'get',return_value=response) as get:
                client=TestClient(app)
                first=client.get('/analysis/indicators?symbol=aapl&points=10')
                self.assertEqual(first.status_code,200,first.text)
                data=first.json()
                self.assertEqual(len(data['series']),10)
                self.assertEqual(data['latest'],data['series'][-1])
                self.assertFalse(data['order_execution_enabled'])
                self.assertEqual(get.call_args.kwargs['params']['outputsize'],200)
                self.assertEqual(client.get('/analysis/indicators?symbol=AAPL&points=1').status_code,200)
                self.assertEqual(get.call_count,1)
                self.assertEqual(guard.stats()['daily_used'],1)

    def test_endpoint_validation(self):
        client=TestClient(app)
        with patch('app.indicators.routes.TwelveDataClient') as broker:
            self.assertEqual(client.get('/analysis/indicators?symbol=UNKNOWN').status_code,400)
            self.assertEqual(client.get('/analysis/indicators?points=61').status_code,422)
            broker.assert_not_called()

    def test_endpoint_provider_error(self):
        with patch('app.indicators.routes.TwelveDataClient') as client:
            client.return_value.get_history.side_effect=MarketDataError('Cuota',429)
            self.assertEqual(TestClient(app).get('/analysis/indicators').status_code,429)

    def test_endpoint_invalid_history(self):
        with patch('app.indicators.routes.TwelveDataClient') as client:
            client.return_value.get_history.return_value={'meta':{}}
            self.assertEqual(TestClient(app).get('/analysis/indicators').status_code,422)

if __name__ == '__main__':
    unittest.main()
