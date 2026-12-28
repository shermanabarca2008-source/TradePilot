"""Pruebas sin red real ni credenciales del usuario."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from app.main import app
from app.strategies.rules import evaluate, combine
from app.strategies.news_context import summarize
from app.market_data import twelve_data
from app.market_data.twelve_data import MarketDataError
from app.market_data.request_guard import RequestGuard
from app.news import market_news
from app.news.market_news import NewsError

NOW = datetime(2026, 12, 27, 20, tzinfo=timezone.utc)
ROUTE = 'app.strategies.routes'


def row(**kwargs):
    return {'close': 100, 'ema20': 100, 'ema50': 100, 'rsi14': 50,
            'macd_histogram': 0, 'bollinger_lower': 95, 'bollinger_upper': 105,
            'atr14': 2, **kwargs}


def article(ident='a', score=0.4, ticker='AAPL', age=2, **kwargs):
    return {'id': ident, 'category': 'stocks', 'tickers': [ticker],
            'sentiment_score': score, 'published_at': (NOW-timedelta(hours=age)).isoformat(),
            **kwargs}


def news(*articles, **kwargs):
    return {'category': 'stocks', 'fetched_at': NOW.isoformat(),
            'delayed_minutes': 15, 'articles': list(articles), **kwargs}


def history(symbol='AAPL', age=1, count=100):
    today = datetime.now(timezone.utc).date()
    rows = []
    for i in range(count):
        value = 100 + i * 0.1
        rows.append({'datetime': (today-timedelta(days=count-i+age-1)).isoformat(),
                     'open': value, 'high': value+1, 'low': value-1,
                     'close': value, 'volume': 10000})
    return {'meta': {'symbol': symbol, 'interval': '1day', 'currency': 'USD'}, 'values': rows}


class RulesTest(unittest.TestCase):
    def test_bullish_trend(self):
        data = evaluate(row(), row(close=108, ema20=104, rsi14=62, macd_histogram=0.3))
        self.assertEqual(data['regime'], 'uptrend')
        self.assertEqual(data['technical_hypothesis'], 'BULLISH')
        self.assertEqual(data['strategies'][1]['hypothesis'], 'WAIT')

    def test_bearish_trend(self):
        data = evaluate(row(), row(close=91, ema20=95, rsi14=38, macd_histogram=-0.3))
        self.assertEqual(data['regime'], 'downtrend')
        self.assertEqual(data['technical_hypothesis'], 'BEARISH')

    def test_extreme_rsi_does_not_trigger_trend(self):
        for rsi in (70, 80, 100):
            with self.subTest(rsi=rsi):
                result = evaluate(row(), row(close=110, ema20=106, rsi14=rsi, macd_histogram=0.2))
                self.assertEqual(result['technical_hypothesis'], 'WAIT')

    def test_macd_conflict(self):
        self.assertEqual(evaluate(row(), row(close=110, ema20=105, rsi14=60, macd_histogram=-0.1))['technical_hypothesis'], 'WAIT')

    def test_bullish_reversion(self):
        result = evaluate(row(close=94, rsi14=25), row(close=96, rsi14=35))
        self.assertEqual(result['regime'], 'range')
        self.assertEqual(result['technical_hypothesis'], 'BULLISH')

    def test_bearish_reversion(self):
        result = evaluate(row(close=106, rsi14=76), row(close=104, rsi14=64))
        self.assertEqual(result['technical_hypothesis'], 'BEARISH')

    def test_no_reversion_without_reentry(self):
        self.assertEqual(evaluate(row(close=94, rsi14=25), row(close=94, rsi14=35))['technical_hypothesis'], 'WAIT')

    def test_no_reversion_in_trend(self):
        self.assertEqual(evaluate(row(close=94, rsi14=25), row(close=96, ema20=104, rsi14=35))['technical_hypothesis'], 'WAIT')

    def test_flat_wait(self):
        self.assertEqual(evaluate(row(), row())['technical_hypothesis'], 'WAIT')

    def test_regime_boundary(self):
        self.assertEqual(evaluate(row(), row(ema20=101))['regime'], 'range')
        self.assertEqual(evaluate(row(), row(ema20=99))['regime'], 'range')

    def test_invalid_indicators(self):
        for value in (None, float('nan'), float('inf'), True, '2', 10**1000):
            with self.subTest(value=type(value).__name__):
                out = evaluate(row(), row(ema20=value))
                self.assertEqual(out['technical_hypothesis'], 'WAIT')
                self.assertEqual(out['reason'], 'indicators_unavailable')

    def test_news_never_creates_signal(self):
        out = evaluate(row(), row())
        self.assertEqual(combine(out, {'status': 'available', 'mean_score': 1})[0], 'WAIT')

    def test_opposing_news_vetoes_both_directions(self):
        for side, sentiment in [('BULLISH', -0.35), ('BEARISH', 0.35)]:
            with self.subTest(side=side):
                signal, reason = combine({'technical_hypothesis': side}, {'status': 'available', 'mean_score': sentiment})
                self.assertEqual((signal, reason), ('WAIT', 'contradictory_news_context'))

    def test_missing_news_not_confirmation(self):
        self.assertEqual(combine({'technical_hypothesis': 'BULLISH'}, {'status': 'disabled'}),
                         ('BULLISH', 'technical_hypothesis_news_unverified'))


class NewsContextTest(unittest.TestCase):
    def test_deduplication_exact_ticker_and_time(self):
        rows = [article('a', 0.2), article('b', 0.4), article('a', 1),
                article('unrelated', -1, 'MSFT'), article('old', -1, age=49),
                article('future', -1, age=-1), article('partial', -1, 'AAP'),
                article('invalid', float('nan')), article('bad', True)]
        context = summarize(news(*rows), 'AAPL', NOW)
        self.assertEqual(context['status'], 'available')
        self.assertEqual(context['article_count'], 2)
        self.assertAlmostEqual(context['mean_score'], 0.3)

    def test_no_articles_is_not_neutral(self):
        context = summarize(news(article(ticker='MSFT')), 'AAPL', NOW)
        self.assertEqual(context['status'], 'insufficient_articles')
        self.assertIsNone(context['mean_score'])

    def test_single_article_is_insufficient(self):
        self.assertIsNone(summarize(news(article()), 'AAPL', NOW)['mean_score'])

    def test_unverified_freshness(self):
        for changes in ({'delayed_minutes': None}, {'delayed_minutes': 61},
                        {'fetched_at': (NOW-timedelta(minutes=31)).isoformat()},
                        {'fetched_at': (NOW+timedelta(minutes=1)).isoformat()}):
            with self.subTest(changes=changes):
                payload = {**news(article(), article('b')), **changes}
                self.assertEqual(summarize(payload, 'AAPL', NOW)['status'], 'freshness_unverified')


class EndpointTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        patcher = patch(ROUTE + '.scanner.scanner.snapshot', return_value={'selected': []})
        self.snapshot = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch(ROUTE + '.TwelveDataClient')
        self.market = patcher.start()
        self.market.return_value.get_history.return_value = history()
        self.addCleanup(patcher.stop)
        patcher = patch(ROUTE + '.MarketNewsClient')
        self.news = patcher.start()
        self.news.return_value.latest.side_effect = NewsError('Test', 429)
        self.addCleanup(patcher.stop)

    def test_manual_symbol_and_readonly(self):
        res = self.client.get('/analysis/strategy?symbol=aapl')
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data['symbol'], 'AAPL')
        self.assertEqual(data['selection'], 'manual')
        self.assertIsNone(data['scanner_rank'])
        self.assertFalse(data['order_execution_enabled'])
        self.assertFalse(data['live_trading_enabled'])
        self.assertFalse(data['backtest_validated'])
        self.assertFalse(data['risk_validated'])
        self.assertEqual(data['mode'], 'paper')
        self.assertEqual(len(data['strategies']), 2)
        self.assertEqual(data['news_context']['status'], 'provider_unavailable')
        self.market.return_value.get_history.assert_called_once_with('AAPL', '1day', 200)
        self.news.return_value.latest.assert_called_once_with('stocks', 'AAPL', 10)

    def test_empty_scanner_no_provider_calls(self):
        self.assertEqual(self.client.get('/analysis/strategy').status_code, 409)
        self.market.assert_not_called()
        self.news.assert_not_called()

    def test_scanner_top(self):
        self.snapshot.return_value = {'selected': [{'symbol': 'MSFT', 'score': 2.1}]}
        self.market.return_value.get_history.return_value = history('MSFT')
        data = self.client.get('/analysis/strategy?include_news=false').json()
        self.assertEqual(data['symbol'], 'MSFT')
        self.assertEqual(data['selection'], 'scanner_top')
        self.assertEqual(data['scanner_rank'], 1)
        self.assertEqual(data['scanner_score'], 2.1)
        self.market.return_value.get_history.assert_called_once_with('MSFT', '1day', 200)
        self.news.assert_not_called()

    def test_news_opt_out(self):
        data = self.client.get('/analysis/strategy?symbol=AAPL&include_news=false').json()
        self.assertEqual(data['news_context']['status'], 'disabled')
        self.news.assert_not_called()

    def test_forex_crypto_skip_news(self):
        for symbol in ('EUR/USD', 'BTC/USD'):
            with self.subTest(symbol=symbol):
                self.market.return_value.get_history.return_value = history(symbol)
                res = self.client.get('/analysis/strategy', params={'symbol': symbol})
                self.assertEqual(res.status_code, 200, res.text)
                self.assertEqual(res.json()['news_context']['status'], 'symbol_news_not_supported')
        self.news.assert_not_called()

    def test_etf_supported(self):
        self.market.return_value.get_history.return_value = history('SPY')
        res = self.client.get('/analysis/strategy?symbol=SPY')
        self.assertEqual(res.status_code, 200, res.text)
        self.news.return_value.latest.assert_called_once_with('stocks', 'SPY', 10)

    def test_reject_unknown_symbol(self):
        self.assertEqual(self.client.get('/analysis/strategy?symbol=UNKNOWN').status_code, 400)
        self.market.assert_not_called()
        self.news.assert_not_called()

    def test_invalid_history_no_news(self):
        self.market.return_value.get_history.return_value = history(age=10)
        self.assertEqual(self.client.get('/analysis/strategy?symbol=AAPL').status_code, 422)
        self.news.assert_not_called()

    def test_market_quota_no_news(self):
        self.market.return_value.get_history.side_effect = MarketDataError('Quota', 429)
        self.assertEqual(self.client.get('/analysis/strategy?symbol=AAPL').status_code, 429)
        self.news.assert_not_called()

    def test_no_post(self):
        self.assertEqual(self.client.post('/analysis/strategy', json={'symbol': 'AAPL'}).status_code, 405)
        self.market.assert_not_called()
        self.news.assert_not_called()


class CacheIntegrationTest(unittest.TestCase):
    def test_reuses_market_and_news_guards(self):
        now = datetime.now(timezone.utc)
        items = [{'id': str(i), 'title': 'Synthetic title', 'url': 'https://example.com/article',
                  'published_at': (now-timedelta(hours=1)).isoformat(), 'category': 'stocks',
                  'tickers': ['AAPL'], 'sentiment': {'headline': {'score': 0.2, 'label': 'positive'}}}
                 for i in range(2)]
        market_payload = history()
        news_payload = {'data': items, 'meta': {'delayed_minutes': 15}}

        def fake_get(url, **kwargs):
            if url == 'https://api.twelvedata.com/time_series':
                payload = market_payload
            elif url == 'https://api.marketnewsapi.com/v1/news':
                payload = news_payload
            else:
                raise AssertionError(f'Unexpected provider: {url}')
            return httpx.Response(200, json=payload, request=httpx.Request('GET', url))

        with TemporaryDirectory() as tmp:
            market_guard = RequestGuard(Path(tmp)/'market.sqlite3', clock=lambda: 100)
            news_guard = RequestGuard(Path(tmp)/'news.sqlite3', clock=lambda: 100)
            with (patch.dict('os.environ', {'TWELVEDATA_API_KEY': 'mock', 'MARKETNEWSAPI_KEY': 'mock'}),
                  patch.object(twelve_data, 'guard', market_guard),
                  patch.object(market_news, 'guard', news_guard),
                  patch.object(httpx, 'get', side_effect=fake_get) as get):
                c = TestClient(app)
                hist = c.get('/analysis/indicators?symbol=AAPL&points=2')
                self.assertEqual(hist.status_code, 200, hist.text)
                for _ in range(2):
                    result = c.get('/analysis/strategy?symbol=AAPL')
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertEqual(result.json()['news_context']['status'], 'available')
                    self.assertEqual(result.json()['news_context']['article_count'], 2)
                    self.assertEqual(result.json()['latest_indicators'], hist.json()['latest'])
                self.assertEqual(get.call_count, 2)
                self.assertEqual(market_guard.stats()['daily_used'], 1)
                self.assertEqual(news_guard.stats()['daily_used'], 1)


if __name__ == '__main__':
    unittest.main()
