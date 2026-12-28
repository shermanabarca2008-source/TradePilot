"""Política inicial de simulación, deliberadamente fija y no calibrada."""
import os
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_UP

D = Decimal
CAPITAL_CAP = D('300')
POSITION_FRACTION = D('0.20')
EXPOSURE_FRACTION = D('0.50')
RISK_FRACTION = D('0.01')
DAILY_LOSS_FRACTION = D('0.02')
EQUITY_FLOOR = D('270')
MAX_POSITIONS = 3
ATR_MULTIPLE = D('2')
MIN_NOTIONAL = D('5')
CENT = D('0.01')
MAX_SNAPSHOT_SECONDS = 30
MAX_CLOCK_SKEW_SECONDS = 60


class RiskDataError(ValueError):
    pass


def number(value):
    """Decimal finito y acotado; rechaza booleanos, nulos y valores extremos."""
    if type(value) not in (str, int, float, Decimal):
        raise RiskDataError('invalid_number')
    try:
        val = D(str(value))
        if not val.is_finite() or val.copy_abs() > D('1e12') or (val and val.copy_abs() < D('1e-12')):
            raise RiskDataError('invalid_number')
        return val
    except (InvalidOperation, ValueError, OverflowError):
        raise RiskDataError('invalid_number') from None


def down(value):
    return value.quantize(CENT, rounding=ROUND_DOWN)


def up(value):
    return value.quantize(CENT, rounding=ROUND_UP)


def fmt(value):
    return format(value, 'f')


MOBILE_PAUSE_GATE_VERSION=1

def pause():
    """Env o pausa persistente; almacenamiento ausente/inválido bloquea."""
    from app.mobile_settings.store import persisted_pause
    value = os.getenv('TRADEPILOT_RISK_PAUSED', 'false').strip().lower()
    return value != 'false' or persisted_pause()


def flags():
    return {'mode': 'paper', 'purpose': 'risk_preview_only',
            'backtest_validated': False, 'risk_validated': False,
            'order_execution_enabled': False, 'live_trading_enabled': False}


def policy():
    return {'policy_version': 'paper-risk-v1', 'paused': pause(),
            'capital_cap_usd': fmt(CAPITAL_CAP), 'equity_floor_usd': fmt(EQUITY_FLOOR),
            'max_position_pct': 20, 'max_total_exposure_pct': 50,
            'risk_budget_per_hypothesis_pct': 1, 'max_decline_vs_previous_close_pct': 2,
            'max_positions': MAX_POSITIONS, 'atr_distance_multiple': 2,
            'min_preview_notional_usd': fmt(MIN_NOTIONAL),
            'margin_allowed': False, 'shorts_allowed': False,
            'new_entries_require_news_context': True,
            'eligible_categories': ['stock', 'etf'],
            'max_snapshot_age_seconds': MAX_SNAPSHOT_SECONDS,
            'limits_calibrated': False, **flags()}
