"""Backtesting diario, long-only, una posición y capital independiente por tramo.

La señal se calcula al cierre previo. Se simula una entrada/salida posterior
en la apertura, con deslizamiento y costos hipotéticos por lado.
"""
from collections import Counter
from hashlib import sha256
import json
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from app.indicators.calculations import series
from app.strategies.rules import evaluate, RULESET
from app.risk.policy import (CAPITAL_CAP, POSITION_FRACTION, EXPOSURE_FRACTION,
                             RISK_FRACTION, DAILY_LOSS_FRACTION, EQUITY_FLOOR,
                             ATR_MULTIPLE, MIN_NOTIONAL, down)

D = Decimal
ZERO = D('0')
ONE = D('1')
QTY_STEP = D('0.00000001')
WARMUP = 60
MIN_WINDOW = 40
STRATEGIES = ('adaptive', 'trend_following', 'mean_reversion',
              'buy_hold_20pct', 'cash')


class BacktestError(ValueError):
    pass


def dec(value):
    return D(str(value))


def money(value):
    return format(value.quantize(D('0.01')), 'f')


def pct(value):
    return format((value*100).quantize(D('0.0001')), 'f')


@dataclass(frozen=True)
class Costs:
    fee_bps: int = 5
    slippage_bps: int = 10

    def __post_init__(self):
        for value in (self.fee_bps, self.slippage_bps):
            if type(value) is not int or not 0 <= value <= 100:
                raise BacktestError('Costos admitidos: 0 a 100 puntos básicos por lado.')

    @property
    def fee(self):
        return D(self.fee_bps)/10000

    @property
    def slip(self):
        return D(self.slippage_bps)/10000

    def buy_price(self, raw):
        return raw*(ONE+self.slip)

    def sell_price(self, raw):
        return raw*(ONE-self.slip)

    def net_sale(self, raw, qty):
        return self.sell_price(raw)*qty*(ONE-self.fee)


@dataclass
class Position:
    qty: Decimal
    entry_cost: Decimal
    stop: Decimal | None


def signal_at(points, index, name):
    output = evaluate(points[index-1], points[index])
    if name == 'adaptive':
        return output['technical_hypothesis']
    return next((item['hypothesis'] for item in output['strategies']
                 if item['strategy'] == name), 'WAIT')


def plan_entry(cash, previous_equity, atr, opening, costs, benchmark=False):
    """Se observa la apertura y se estima el llenado; no usa máximo/mínimo/cierre del día."""
    base = min(previous_equity, CAPITAL_CAP)
    price = costs.buy_price(opening)
    budget = min(cash, base*POSITION_FRACTION, base*EXPOSURE_FRACTION)
    unit_cost = price*(ONE+costs.fee)
    stop = None
    if not benchmark:
        if atr is None:
            return None, 'atr_unavailable'
        distance = ATR_MULTIPLE*dec(atr)
        stop = price-distance
        # Una distancia menor que el deslizamiento no da un stop válido bajo apertura.
        if distance <= ZERO or stop <= ZERO or stop >= opening:
            return None, 'invalid_stop_distance'
        risk_budget = down(base*RISK_FRACTION)
        loss_per_unit = unit_cost-costs.net_sale(stop, ONE)
        if loss_per_unit <= ZERO:
            return None, 'invalid_stop_distance'
        budget = min(budget, risk_budget/loss_per_unit*unit_cost)
    budget = down(budget)
    # El límite de exposición incluye la comisión de entrada para ser conservador.
    qty = (budget/unit_cost).quantize(QTY_STEP, rounding=ROUND_DOWN)
    if qty <= ZERO or qty*unit_cost < MIN_NOTIONAL:
        return None, 'size_below_minimum'
    return Position(qty, qty*unit_cost, stop), None


def simulate_window(candles, points, start, end, name, costs, details=False):
    """Tramo [start,end), reinicia efectivo, sin posiciones heredadas."""
    if not 2 <= start < end <= len(candles) or len(points) != len(candles) or name not in STRATEGIES:
        raise BacktestError('Ventana o estrategia inválida.')
    cash = CAPITAL_CAP
    held = None
    prior_equity = peak = CAPITAL_CAP
    previous_change = ZERO
    max_drawdown = ZERO
    worst_daily = None
    realized = ZERO
    fees = slippage = ZERO
    entries = closed = wins = stops = exposure_days = 0
    trade_log, curve = [], []
    blocked = Counter()
    signal_counts = Counter()

    def sell(raw, candle, reason, signal_date=None):
        nonlocal cash, held, realized, fees, slippage, closed, wins, stops
        price = costs.sell_price(raw)
        qty = held.qty
        fee = price*qty*costs.fee
        slip_paid = (raw-price)*qty
        proceeds = price*qty-fee
        pnl = proceeds-held.entry_cost
        cash += proceeds
        realized += pnl
        fees += fee
        slippage += slip_paid
        closed += 1
        wins += pnl > ZERO
        stops += reason in ('stop_gap','stop_intraday')
        if details:
            trade_log.append({'date':candle.day.isoformat(), 'side':'sell',
                'reason':reason, 'signal_date':signal_date, 'raw_reference':str(raw),
                'fill_price':str(price), 'quantity':str(qty),
                'fee_usd':money(fee), 'realized_pnl_usd':money(pnl),
                'cash_after_usd':money(cash)})
        held = None

    for i in range(start,end):
        candle = candles[i]
        opening, low, close = (dec(v) for v in (candle.open,candle.low,candle.close))
        signal_date = candles[i-1].day.isoformat()
        direction = signal_at(points, i-1, name) if name in STRATEGIES[:3] else 'WAIT'
        signal_counts[direction] += 1
        was_held = held is not None

        # Gaps contra el stop se valoran a apertura, no al stop anterior.
        if held is not None and held.stop is not None and opening <= held.stop:
            sell(opening,candle,'stop_gap')
        elif held is not None and direction == 'BEARISH':
            sell(opening,candle,'bearish_previous_close',signal_date)

        # Nunca reentrada en el mismo día tras una salida, ni apertura de cortos.
        is_benchmark_entry = name == 'buy_hold_20pct' and i == start
        if not was_held and held is None and (direction == 'BULLISH' or is_benchmark_entry):
            if not is_benchmark_entry and (prior_equity <= EQUITY_FLOOR or previous_change <= -DAILY_LOSS_FRACTION):
                blocked['equity_floor' if prior_equity <= EQUITY_FLOOR else 'previous_session_loss_cooldown'] += 1
            else:
                plan,reason = plan_entry(cash,prior_equity,points[i-1].get('atr14'),
                                         opening,costs,benchmark=is_benchmark_entry)
                if plan is None:
                    blocked[reason] += 1
                else:
                    held = plan
                    price = costs.buy_price(opening)
                    fee = price*held.qty*costs.fee
                    fees += fee
                    slippage += (price-opening)*held.qty
                    cash -= held.entry_cost
                    entries += 1
                    if details:
                        trade_log.append({'date':candle.day.isoformat(), 'side':'buy',
                            'reason':'benchmark_initial' if is_benchmark_entry else 'bullish_previous_close',
                            'signal_date':None if is_benchmark_entry else signal_date,
                            'raw_reference':str(opening),'fill_price':str(price),
                            'quantity':str(held.qty),'fee_usd':money(fee),
                            'stop_reference':str(held.stop) if held.stop is not None else None,
                            'cash_after_usd':money(cash)})
        # Se activa también para una entrada ocurrida a apertura de esta sesión.
        if held is not None and held.stop is not None and low <= held.stop:
            sell(held.stop,candle,'stop_intraday')

        equity = cash + (costs.net_sale(close,held.qty) if held else ZERO)
        exposure_days += held is not None
        peak = max(peak,equity)
        max_drawdown = max(max_drawdown,(peak-equity)/peak)
        daily_change = equity/prior_equity-ONE
        worst_daily = daily_change if worst_daily is None else min(worst_daily,daily_change)
        previous_change = daily_change
        prior_equity = equity
        if details:
            curve.append({'date':candle.day.isoformat(),'equity_net_usd':money(equity),
                          'cash_usd':money(cash), 'held_at_close':held is not None})

    gross = held.qty*dec(candles[end-1].close) if held else ZERO
    net = costs.net_sale(dec(candles[end-1].close),held.qty) if held else ZERO
    unrealized = net-held.entry_cost if held else ZERO
    # Cierre del tramo por valoración de liquidación teórica, no venta ficticia.
    result = {'strategy':name, 'sessions':end-start, 'initial_capital_usd':money(CAPITAL_CAP),
        'end_equity_net_usd':money(prior_equity), 'return_pct':pct(prior_equity/CAPITAL_CAP-ONE),
        'max_drawdown_pct':pct(max_drawdown),'worst_session_return_pct':pct(worst_daily),
        'end_cash_usd':money(cash),'realized_pnl_usd':money(realized),
        'unrealized_net_pnl_usd':money(unrealized),
        'entries':entries,'closed_trades':closed,'winning_trades':wins,
        'win_rate_pct':pct(D(wins)/closed) if closed else None,
        'stop_exits':stops,'held_at_end':held is not None,'held_at_close_sessions':exposure_days,
        'fees_paid_usd':money(fees),'modeled_slippage_paid_usd':money(slippage),
        'estimated_unpaid_exit_cost_usd':money(gross-net),
        'blocked_entries':dict(blocked),'signal_counts':dict(signal_counts) if name in STRATEGIES[:3] else None}
    if details:
        result.update(trades=trade_log,equity_curve=curve)
    return result


def run_backtest(candles, costs, details=False):
    total = len(candles)
    if not WARMUP+2*MIN_WINDOW <= total <= 200:
        raise BacktestError('Se requieren 140 a 200 velas cerradas: 60 de preparación y al menos 40 por tramo.')
    if any(a.day >= b.day for a,b in zip(candles,candles[1:])):
        raise BacktestError('Las fechas deben estar ordenadas y ser únicas.')
    points = series(candles)
    middle = WARMUP+(total-WARMUP)//2
    def window(name,start,end):
        return {'name':name,'first_session':candles[start].day.isoformat(),
                'last_session':candles[end-1].day.isoformat(),'sessions':end-start,
                'results':[simulate_window(candles,points,start,end,method,costs,details)
                           for method in STRATEGIES]}
    serialized = json.dumps([[c.day.isoformat(),c.open,c.high,c.low,c.close,c.volume] for c in candles],
                            separators=(',',':'),allow_nan=False)
    return {'ruleset':RULESET,'model_version':'daily-technical-long-only-v1',
        'normalized_history_sha256':sha256(serialized.encode()).hexdigest(),
        'assumptions':{'signal':'previous_daily_close', 'execution':'next_open_observed_plus_costs',
                        'end_valuation':'net_hypothetical_liquidation_at_last_close',
                        'daily_loss_control':'cooldown_after_previous_session_decline',
                        'position_cap_pct':20, 'long_only':True,
                        'dividends_and_corporate_actions_verified':False},
        'warmup_sessions':WARMUP,'closed_bars_available':total,
        'costs_per_side':{'fee_bps':costs.fee_bps,'slippage_bps':costs.slippage_bps,
                          'hypothetical_not_broker_schedule':True},
        'windows':[window('first_period',WARMUP,middle),window('later_period',middle,total)],
        'historical_news_included':False,'historical_scanner_included':False,
        'full_risk_policy_reproduced':False,'backtest_validated':False,
        'risk_validated':False,'order_execution_enabled':False,'live_trading_enabled':False,
        'purpose':'historical_technical_research_only','mode':'paper'}
