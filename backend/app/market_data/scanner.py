"""Escáner manual y acotado: prioriza datos para análisis, nunca órdenes."""
from dataclasses import dataclass, asdict
from datetime import date, datetime, timezone, timedelta
from math import isfinite, log
from statistics import median, stdev
from threading import Lock

from app.market_data.twelve_data import TwelveDataClient, MarketDataError


@dataclass(frozen=True)
class Asset:
    symbol: str
    category: str


# Universo inicial explícito; las puntuaciones, no el catálogo, son dinámicas.
_GROUPS = {
    'stock': 'AAPL MSFT NVDA AMZN GOOGL META TSLA JPM V WMT COST KO PEP AMD INTC NFLX DIS XOM UNH AVGO',
    'etf': 'SPY QQQ VOO VTI IWM DIA GLD TLT XLE XLK',
    'forex': 'EUR/USD GBP/USD USD/JPY USD/CHF AUD/USD USD/CAD NZD/USD EUR/GBP EUR/JPY GBP/JPY',
    'crypto': 'BTC/USD ETH/USD SOL/USD XRP/USD ADA/USD DOGE/USD LTC/USD BCH/USD LINK/USD AVAX/USD',
}
CATALOG = tuple(Asset(symbols[i], category)
                for i in range(20)
                for category, text in _GROUPS.items()
                for symbols in [text.split()] if i < len(symbols))


class InvalidHistory(ValueError):
    pass


def positive(value):
    if isinstance(value, bool):
        raise InvalidHistory('Valor numérico inválido.')
    try:
        n = float(value)
    except (ValueError, TypeError, OverflowError):
        raise InvalidHistory('Valor numérico inválido.') from None
    if not isfinite(n) or n <= 0:
        raise InvalidHistory('Precio o volumen no positivo o no finito.')
    return n


def analyze(asset, data, now):
    """Compara 5 sesiones con volatilidad histórica; no estima probabilidad de ganar."""
    today = now.date()
    if not isinstance(data, dict) or not isinstance(data.get('meta'), dict):
        raise InvalidHistory('Metadatos ausentes.')
    meta = data['meta']
    if str(meta.get('symbol', '')).upper() != asset.symbol or meta.get('interval') != '1day':
        raise InvalidHistory('Símbolo o intervalo no coincide.')
    if asset.category in ('stock', 'etf') and meta.get('currency') != 'USD':
        raise InvalidHistory('Moneda inesperada para instrumento estadounidense.')
    rows = data.get('values')
    if not isinstance(rows, list):
        raise InvalidHistory('Historial ausente.')
    candles = {}
    for row in rows:
        try:
            day = date.fromisoformat(row['datetime'])
            if day > today:
                raise InvalidHistory('Fecha futura.')
            if day == today:
                continue  # criterio UTC conservador: no analizar la vela de hoy
            if day in candles:
                raise InvalidHistory('Fecha duplicada.')
            o, h, low, c = (positive(row[k]) for k in ('open', 'high', 'low', 'close'))
            if not low <= min(o, c) <= max(o, c) <= h:
                raise InvalidHistory('OHLC incoherente.')
            v = positive(row['volume']) if asset.category in ('stock', 'etf') else None
            candles[day] = (c, v)
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, InvalidHistory):
                raise
            raise InvalidHistory('Vela incompleta o inválida.') from None
    days = sorted(candles)
    if len(days) < 21:
        raise InvalidHistory('Se requieren al menos 21 velas diarias cerradas.')
    days = days[-21:]
    max_gap = 2 if asset.category == 'crypto' else 4
    if (today - days[-1]).days > max_gap or any((b-a).days > max_gap for a,b in zip(days,days[1:])):
        raise InvalidHistory('Historial antiguo o con huecos excesivos.')
    prices = [candles[d][0] for d in days]
    logs = [log(b)-log(a) for a,b in zip(prices,prices[1:])]
    volatility = stdev(logs)
    change = sum(logs[-5:])
    if volatility < 1e-8:
        raise InvalidHistory('Volatilidad insuficiente para clasificar.')
    turnover = None
    if asset.category in ('stock', 'etf'):
        turnover = median(candles[d][0]*candles[d][1] for d in days)
        if not isfinite(turnover) or turnover < 1_000_000:
            raise InvalidHistory('Volumen monetario histórico insuficiente.')
    return {**asdict(asset), 'score': round(abs(change)/(volatility*5**0.5), 4),
            'return_5_sessions_pct': round((prices[-1]/prices[-6]-1)*100, 4),
            'daily_volatility_pct': round(volatility*100, 4),
            'median_turnover_usd': round(turnover,2) if turnover is not None else None,
            'last_closed_date': days[-1].isoformat(), 'sample_size': len(days),
            'analyzed_at_utc': now.isoformat()}


class MarketScanner:
    def __init__(self, catalog=CATALOG, client_factory=TwelveDataClient,
                 clock=lambda: datetime.now(timezone.utc)):
        self.catalog = tuple(catalog)
        self.client_factory = client_factory
        self.clock = clock
        self.cursor = 0
        self.results = {}
        self.lock = Lock()

    def _snapshot(self, limit):
        now = self.clock()
        valid = [r for r in self.results.values()
                 if now - datetime.fromisoformat(r['analyzed_at_utc']) < timedelta(hours=24)
                 and (now.date()-date.fromisoformat(r['last_closed_date'])).days <= (2 if r['category']=='crypto' else 4)]
        valid.sort(key=lambda r: (-r['score'], r['symbol']))
        return {'catalog_size': len(self.catalog), 'next_offset': self.cursor,
                'eligible_count': len(valid), 'selected': [dict(r) for r in valid[:limit]],
                'purpose': 'analysis_only', 'orders_enabled': False,
                'storage': 'process_memory', 'freshness_rule': 'approximate_calendar_days_utc'}

    def snapshot(self, limit=15):
        with self.lock:
            return self._snapshot(limit)

    def scan(self, batch_size=5):
        if not 1 <= batch_size <= 5:
            raise ValueError('Lote entre 1 y 5.')
        with self.lock:
            client = self.client_factory()
            evaluated, rejected = [], []
            paused = None
            for _ in range(min(batch_size, len(self.catalog))):
                asset = self.catalog[self.cursor]
                try:
                    data = client.get_history(asset.symbol, '1day', 30)
                    row = analyze(asset, data, self.clock())
                except MarketDataError as exc:
                    self.results.pop(asset.symbol, None)
                    if exc.code in (429, 503, 504):
                        paused = {'symbol': asset.symbol, 'code': exc.code, 'reason': str(exc)}
                        break  # no reintentar ni avanzar hasta la siguiente invocación
                    rejected.append({'symbol': asset.symbol, 'reason': str(exc), 'code': exc.code})
                except InvalidHistory as exc:
                    self.results.pop(asset.symbol, None)
                    rejected.append({'symbol': asset.symbol, 'reason': str(exc)})
                else:
                    self.results[asset.symbol] = row
                    evaluated.append(dict(row))
                self.cursor = (self.cursor+1) % len(self.catalog)
            return {'evaluated': evaluated, 'rejected': rejected, 'paused': paused,
                    **self._snapshot(15)}


scanner = MarketScanner()
