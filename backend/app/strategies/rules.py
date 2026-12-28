"""Reglas deterministas de investigación sobre dos velas ya cerradas.

Los umbrales de esta versión son hipótesis iniciales, no calibradas.
La dirección bajista no equivale a una orden de venta ni a abrir cortos.
"""
from math import isfinite

RULESET = 'experimental-daily-v1'
REGIME_GAP_PCT = 1.0
NEWS_CONFLICT = 0.35
REQUIRED = ('close', 'ema20', 'ema50', 'rsi14', 'macd_histogram',
            'bollinger_lower', 'bollinger_upper', 'atr14')


def finite(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def valid_row(row):
    return (isinstance(row, dict)
            and all(finite(row.get(k)) for k in REQUIRED)
            and min(row['close'], row['ema20'], row['ema50']) > 0
            and 0 <= row['rsi14'] <= 100
            and row['atr14'] >= 0
            and row['bollinger_lower'] <= row['bollinger_upper'])


def result(name, signal, reasons):
    return {'strategy': name, 'hypothesis': signal, 'reasons': reasons}


def evaluate(previous, latest):
    """El resultado es reproducible; no usa precios futuros, noticias ni posiciones."""
    if not valid_row(previous) or not valid_row(latest):
        return {'regime': 'unknown', 'ema_gap_pct': None, 'atr_pct': None,
                'strategies': [], 'technical_hypothesis': 'WAIT',
                'reason': 'indicators_unavailable'}
    c, fast, slow, rsi, hist, lower, upper, atr = (latest[k] for k in REQUIRED)
    gap = round((fast / slow - 1) * 100, 6)
    regime = 'uptrend' if gap > REGIME_GAP_PCT else 'downtrend' if gap < -REGIME_GAP_PCT else 'range'
    # Un RSI extremo no activa entradas siguiendo tendencia.
    if regime == 'uptrend' and c > fast and 50 <= rsi < 70 and hist > 0:
        trend = result('trend_following', 'BULLISH', ['ema20_above_ema50', 'close_above_ema20', 'rsi_50_to_70', 'macd_hist_positive'])
    elif regime == 'downtrend' and c < fast and 30 < rsi <= 50 and hist < 0:
        trend = result('trend_following', 'BEARISH', ['ema20_below_ema50', 'close_below_ema20', 'rsi_30_to_50', 'macd_hist_negative'])
    else:
        trend = result('trend_following', 'WAIT', ['trend_conditions_not_met'])
    # Regreso al interior de las bandas y salida de RSI extremo, solo en rango.
    if (regime == 'range' and previous['close'] < previous['bollinger_lower']
            and lower < c < upper and previous['rsi14'] < 30 <= rsi < 50):
        reversion = result('mean_reversion', 'BULLISH', ['reentry_from_lower_band', 'rsi_recovery'])
    elif (regime == 'range' and previous['close'] > previous['bollinger_upper']
            and lower < c < upper and previous['rsi14'] > 70 >= rsi > 50):
        reversion = result('mean_reversion', 'BEARISH', ['reentry_from_upper_band', 'rsi_cooling'])
    else:
        reversion = result('mean_reversion', 'WAIT', ['reversion_conditions_not_met'])
    proposals = {s['hypothesis'] for s in (trend, reversion)} - {'WAIT'}
    signal = proposals.pop() if len(proposals) == 1 else 'WAIT'
    return {'regime': regime, 'ema_gap_pct': round(gap, 6),
            'atr_pct': round(atr/c*100, 6),
            'strategies': [trend, reversion], 'technical_hypothesis': signal,
            'reason': 'rule_matched' if signal != 'WAIT' else 'no_unambiguous_rule'}


def combine(technical, context):
    """Una noticia nunca crea una señal; únicamente puede vetar una ya existente."""
    signal = technical['technical_hypothesis']
    if signal == 'WAIT':
        return 'WAIT', technical['reason']
    if context.get('status') == 'available':
        mean = context['mean_score']
        if ((signal == 'BULLISH' and mean <= -NEWS_CONFLICT)
                or (signal == 'BEARISH' and mean >= NEWS_CONFLICT)):
            return 'WAIT', 'contradictory_news_context'
        return signal, 'technical_hypothesis_not_vetoed'
    return signal, 'technical_hypothesis_news_unverified'
