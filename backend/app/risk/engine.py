"""Funciones puras para evaluación de riesgo, independientes de la red."""
from datetime import datetime, timezone
from decimal import ROUND_DOWN
from .policy import (D, CAPITAL_CAP, POSITION_FRACTION, EXPOSURE_FRACTION,
                     RISK_FRACTION, DAILY_LOSS_FRACTION, EQUITY_FLOOR,
                     MAX_POSITIONS, ATR_MULTIPLE, MIN_NOTIONAL,
                     MAX_SNAPSHOT_SECONDS, MAX_CLOCK_SKEW_SECONDS, RiskDataError,
                     number, down, up, fmt)


def utc(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


def age_valid(snapshot, now):
    try:
        start, finish = snapshot['started_at'], snapshot['finished_at']
        return start <= finish <= now and (now-start).total_seconds() <= MAX_SNAPSHOT_SECONDS
    except (KeyError, TypeError, AttributeError):
        return False


def assess(snapshot, now):
    """No interpreta ausencia de posiciones, órdenes o campos como cero."""
    reasons = []
    report = {'snapshot_available': True, 'metrics': {}, 'block_reasons': reasons}
    internal = None
    if not age_valid(snapshot, now):
        reasons.append('snapshot_too_old')
    try:
        a, p, o, clock = (snapshot[k] for k in ('account','positions','orders','clock'))
        if not all(isinstance(x, dict) for x in (a,p,o,clock)):
            raise RiskDataError('invalid_snapshot')
        if a.get('status') != 'ACTIVE' or a.get('currency') != 'USD':
            reasons.append('account_not_active_usd')
        if (a.get('account_blocked') is not False or a.get('trading_blocked') is not False
                or a.get('trade_suspended_by_user') is True
                or (a.get('trade_suspended_by_user') is not None and type(a['trade_suspended_by_user']) is not bool)):
            reasons.append('account_blocked_or_unverified')
        if any(a.get(k) is not None and number(a[k]) != 0 for k in ('pending_transfer_in','pending_transfer_out')):
            reasons.append('pending_account_transfer')
        cash, eq, last, bp, long, short = (number(a.get(k)) for k in
            ('cash','equity','last_equity','buying_power','long_market_value','short_market_value'))
        if eq <= 0 or last <= 0 or bp < 0 or long < 0:
            raise RiskDataError('invalid_account_balances')
        if cash < 0 or short != 0:
            reasons.append('margin_or_short_exposure')
        equity_change = (eq-last)/last
        if equity_change <= -DAILY_LOSS_FRACTION:
            reasons.append('daily_decline_limit')
        if eq <= EQUITY_FLOOR:
            reasons.append('equity_floor_reached')
        positions = p.get('positions')
        orders = o.get('orders')
        if (not isinstance(positions,list) or type(p.get('count')) is not int or p['count'] != len(positions)
                or not isinstance(orders,list) or type(o.get('count')) is not int or o['count'] != len(orders)
                or o.get('status_filter') != 'open'):
            raise RiskDataError('positions_or_orders_unverified')
        if orders:
            reasons.append('open_orders_present')
        held = {}
        for item in positions:
            if not isinstance(item,dict):
                raise RiskDataError('invalid_position')
            symbol = item.get('symbol')
            if not isinstance(symbol,str) or not symbol.strip() or symbol != symbol.upper() or symbol in held:
                raise RiskDataError('invalid_or_duplicate_position')
            qty, mv = number(item.get('qty')), number(item.get('market_value'))
            if item.get('asset_class') != 'us_equity' or item.get('side') != 'long' or qty <= 0 or mv <= 0:
                reasons.append('unsupported_or_short_position')
            held[symbol] = {'value': abs(mv), 'quantity': qty}
        total = sum((x['value'] for x in held.values()), D(0))
        # Las consultas son secuenciales: tolerancia conservadora para variaciones
        # de valoración, no una garantía de consistencia transaccional.
        tol = max(D('0.50'), eq * D('0.005'))
        if abs(cash+long+short-eq) > tol or abs(total-long) > tol:
            reasons.append('portfolio_values_inconsistent')
        exposure = max(total,long)
        base = min(eq, CAPITAL_CAP)
        if exposure >= base*EXPOSURE_FRACTION:
            reasons.append('total_exposure_limit')
        if len(held) >= MAX_POSITIONS:
            reasons.append('position_count_limit')
        if any(x['value'] >= base*POSITION_FRACTION for x in held.values()):
            reasons.append('existing_position_limit')
        if min(cash,bp) < MIN_NOTIONAL:
            reasons.append('insufficient_cash_or_buying_power')
        ts = utc(clock.get('timestamp'))
        is_open = clock.get('is_open')
        if ts is None or abs((now-ts).total_seconds()) > MAX_CLOCK_SKEW_SECONDS or type(is_open) is not bool:
            reasons.append('market_clock_unverified')
        elif not is_open:
            reasons.append('market_closed')
        report['metrics'] = {'cash_usd': fmt(cash), 'equity_usd': fmt(eq),
            'previous_close_equity_usd': fmt(last), 'change_vs_previous_close_pct': fmt((equity_change*100).quantize(D('0.0001'))),
            'sizing_capital_usd': fmt(base), 'gross_exposure_usd': fmt(exposure),
            'position_count': len(held), 'open_order_count': len(orders),
            'market_open': is_open if type(is_open) is bool else None,
            'previous_close_baseline_verified_by_tradepilot': False}
        internal = {'cash': cash, 'buying_power': bp, 'equity': eq, 'base': base,
                    'exposure': exposure, 'held': held}
    except (RiskDataError, KeyError, TypeError, AttributeError, ArithmeticError):
        reasons.append('broker_data_invalid_or_incomplete')
    report['block_reasons'] = list(dict.fromkeys(reasons))
    report['status'] = 'BLOCKED' if reasons else 'CHECKS_PASSED'
    return report, internal


def decision(status, *reasons, plan=None):
    return {'decision': status, 'reasons': list(reasons), 'illustrative_plan': plan}


def preview(symbol, signal, internal):
    """No calcula una orden. Estima tamaño/ATR con cierre histórico."""
    if (not isinstance(signal,dict) or signal.get('symbol') != symbol
            or signal.get('mode') != 'paper' or signal.get('order_execution_enabled') is not False
            or signal.get('live_trading_enabled') is not False):
        return decision('BLOCKED','strategy_response_invalid')
    hypothesis = signal.get('hypothesis')
    held = internal['held']
    if hypothesis == 'WAIT':
        return decision('WAIT','no_directional_hypothesis')
    if hypothesis == 'BEARISH':
        return decision('REVIEW_EXIT','existing_long_position_review_only') if symbol in held else decision('WAIT','no_long_position_no_shorts')
    if hypothesis != 'BULLISH':
        return decision('BLOCKED','strategy_response_invalid')
    if symbol in held:
        return decision('BLOCKED','already_holding_symbol')
    context = signal.get('news_context')
    if not isinstance(context,dict) or context.get('status') != 'available':
        return decision('BLOCKED','entry_news_context_unverified')
    try:
        latest = signal['latest_indicators']
        price, atr = number(latest.get('close')), number(latest.get('atr14'))
        distance = ATR_MULTIPLE*atr
        if price <= 0 or distance <= 0 or distance >= price:
            return decision('BLOCKED','invalid_historical_price_or_atr')
        base = internal['base']
        budget = down(base*RISK_FRACTION)
        exposure_room = max(D(0),base*EXPOSURE_FRACTION-internal['exposure'])
        cap = min(internal['cash'],internal['buying_power'],base*POSITION_FRACTION,
                  exposure_room,budget*price/distance)
        notional = down(max(D(0),cap))
        if notional < MIN_NOTIONAL:
            return decision('BLOCKED','size_below_preview_minimum')
        quantity = (notional/price).quantize(D('0.00000001'),rounding=ROUND_DOWN)
        if quantity <= 0:
            return decision('BLOCKED','estimated_quantity_below_precision')
        estimated_loss = up(notional/price*distance)
        if estimated_loss > budget:
            return decision('BLOCKED','estimated_risk_exceeds_budget')
        return decision('LIMITS_PASS_SIMULATION','historical_estimate_only',plan={
            'reference_close_usd': fmt(price), 'reference_stop_distance_usd': fmt(distance),
            'reference_stop_level_usd': fmt(price-distance), 'notional_cap_usd': fmt(notional),
            'estimated_quantity': fmt(quantity), 'estimated_loss_at_reference_distance_usd': fmt(estimated_loss),
            'risk_budget_usd': fmt(budget), 'asset_tradability_verified': False,
            'fractionability_verified': False, 'live_price_verified': False,
            'stop_order_created': False})
    except (RiskDataError, KeyError, TypeError, AttributeError, ArithmeticError):
        return decision('BLOCKED','strategy_indicators_invalid')
