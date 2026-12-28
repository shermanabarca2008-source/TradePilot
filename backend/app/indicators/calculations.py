"""Cálculos deterministas sobre velas diarias; biblioteca estándar."""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from math import isfinite
from statistics import mean, pstdev


class IndicatorError(ValueError):
    """Historial insuficiente, antiguo o inválido."""


@dataclass(frozen=True)
class Candle:
    day: date
    open: float
    high: float
    low: float
    close: float
    volume: float | None


def number(value, *, volume=False):
    try:
        if isinstance(value, bool):
            raise ValueError
        value = float(value)
        valid = 0 <= value <= 1e18 if volume else 1e-12 <= value <= 1e12
        if not isfinite(value) or not valid:
            raise ValueError
        return value
    except (ValueError, TypeError, OverflowError):
        raise IndicatorError('Valor numérico inválido o fuera del rango admitido.') from None


def normalize(data, symbol, category, now):
    """Descarta día UTC actual y comprueba antigüedad aproximada y huecos."""
    if not isinstance(data, dict) or not isinstance(data.get('meta'), dict):
        raise IndicatorError('Metadatos ausentes.')
    meta = data['meta']
    if str(meta.get('symbol', '')).upper() != symbol or meta.get('interval') != '1day':
        raise IndicatorError('Símbolo o intervalo incorrecto.')
    if category in ('stock', 'etf') and meta.get('currency') != 'USD':
        raise IndicatorError('Se esperaba moneda USD.')
    rows = data.get('values')
    if not isinstance(rows, list) or len(rows) > 200:
        raise IndicatorError('Historial ausente o demasiado extenso.')
    today = now.astimezone(timezone.utc).date()
    by_day = {}
    for row in rows:
        try:
            day = date.fromisoformat(row['datetime'])
            if day > today:
                raise IndicatorError('Fecha futura en el historial.')
            if day == today:
                continue
            if day in by_day:
                raise IndicatorError('Fecha duplicada.')
            o, h, l, c = (number(row[k]) for k in ('open', 'high', 'low', 'close'))
            if not l <= min(o, c) <= max(o, c) <= h:
                raise IndicatorError('Vela OHLC incoherente.')
            # Para divisas no se presume volumen comparable ni centralizado.
            v = row.get('volume')
            v = None if category == 'forex' or v is None or v == '' else number(v, volume=True)
            by_day[day] = Candle(day, o, h, l, c, v)
        except IndicatorError:
            raise
        except (KeyError, ValueError, TypeError, AttributeError):
            raise IndicatorError('Vela incompleta o fecha inválida.') from None
    candles = [by_day[d] for d in sorted(by_day)]
    if len(candles) < 60:
        raise IndicatorError('Se requieren al menos 60 velas anteriores al día UTC actual.')
    gap = 2 if category == 'crypto' else 4
    if (today - candles[-1].day).days > gap:
        raise IndicatorError('Historial demasiado antiguo.')
    if any((b.day - a.day).days > gap for a,b in zip(candles, candles[1:])):
        raise IndicatorError('Huecos excesivos en el historial.')
    return candles


def sma(values, period):
    """Media simple; None antes de completar la ventana."""
    return [None if i+1 < period else mean(values[i+1-period:i+1])
            for i in range(len(values))]


def smooth(values, period, alpha):
    """Suavizado con semilla SMA. Los None iniciales no se convierten en cero."""
    result = [None] * len(values)
    start = next((i for i,v in enumerate(values) if v is not None), len(values))
    seed = start + period - 1
    if seed >= len(values):
        return result
    result[seed] = mean(values[start:seed+1])
    for i in range(seed+1, len(values)):
        result[i] = result[i-1] + alpha*(values[i]-result[i-1])
    return result


def ema(values, period):
    return smooth(values, period, 2/(period+1))


def rsi(values, period=14):
    changes = [None]+[b-a for a,b in zip(values, values[1:])]
    gains = smooth([None]+[max(c,0) for c in changes[1:]], period, 1/period)
    losses = smooth([None]+[max(-c,0) for c in changes[1:]], period, 1/period)
    result = []
    for g,l in zip(gains, losses):
        if g is None or l is None:
            result.append(None)
        elif g == 0 and l == 0:
            result.append(50.0)
        elif l == 0:
            result.append(100.0)
        else:
            result.append(100-100/(1+g/l))
    return result


def atr(candles, period=14):
    # Exige cierre previo: primera TR en la segunda vela.
    tr = [None]+[max(b.high-b.low, abs(b.high-a.close), abs(b.low-a.close))
                 for a,b in zip(candles, candles[1:])]
    return smooth(tr, period, 1/period)


def macd(values):
    fast, slow = ema(values,12), ema(values,26)
    line = [None if a is None or b is None else a-b for a,b in zip(fast,slow)]
    signal = ema(line,9)
    histogram = [None if a is None or b is None else a-b for a,b in zip(line,signal)]
    return line,signal,histogram


def series(candles):
    closes = [c.close for c in candles]
    simple = sma(closes,20)
    exp20, exp50 = ema(closes,20), ema(closes,50)
    r = rsi(closes)
    a = atr(candles)
    m,s,h = macd(closes)
    output = []
    def rounded(n):
        return None if n is None else round(n,10)
    for i,c in enumerate(candles):
        window = closes[i-19:i+1] if i >= 19 else []
        deviation = 2*pstdev(window) if window else None
        previous = candles[i-20:i] if i >= 20 else []
        vol = [p.volume for p in previous]
        avg = mean(vol) if vol and all(v is not None for v in vol) else None
        relative = c.volume/avg if c.volume is not None and avg is not None and avg > 0 else None
        output.append({
            'date': c.day.isoformat(), 'open': c.open, 'high': c.high, 'low': c.low,
            'close': c.close, 'volume': c.volume,
            'sma20': rounded(simple[i]), 'ema20': rounded(exp20[i]), 'ema50': rounded(exp50[i]),
            'rsi14': rounded(r[i]), 'atr14': rounded(a[i]),
            'macd': rounded(m[i]), 'macd_signal': rounded(s[i]), 'macd_histogram': rounded(h[i]),
            'bollinger_middle': rounded(simple[i]),
            'bollinger_upper': rounded(simple[i]+deviation if deviation is not None else None),
            'bollinger_lower': rounded(simple[i]-deviation if deviation is not None else None),
            'relative_volume20': rounded(relative),
            'support20': min(p.low for p in previous) if previous else None,
            'resistance20': max(p.high for p in previous) if previous else None,
        })
    return output
