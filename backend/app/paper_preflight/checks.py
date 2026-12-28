"""Controles y cálculos puros de validación operativa; no son órdenes."""
from decimal import Decimal as D, ROUND_DOWN
from app.risk.policy import (number, fmt, down, up, CAPITAL_CAP, POSITION_FRACTION,
                             EXPOSURE_FRACTION,RISK_FRACTION,MIN_NOTIONAL,ATR_MULTIPLE)
from app.paper_proposals.model import ASSETS,dedup_key
from app.risk.engine import utc

MAX_QUOTE_AGE=30
MAX_SPREAD_PCT=D('0.50')
MAX_DRIFT_PCT=D('5')
MIN_CLOSE_SECONDS=60
SLIP=D('0.001')
FEE=D('0.0005')
QTY_STEP=D('0.000001')


class CheckError(ValueError):
    def __init__(self,reason):
        super().__init__(reason)
        self.reason=reason


def flags():
    return {'mode':'paper','preflight_only':True,'submitted_to_broker':False,
            'execution_authorized':False,'order_execution_enabled':False,
            'live_trading_enabled':False,'risk_validated':False,'backtest_validated':False,
            'revalidation_required_before_any_order':True,'stop_order_created':False}


def blocked(*reasons,**extra):
    return {'status':'BLOCKED','reasons':list(reasons),'sizing_estimate':None,**extra,**flags()}


def asset_info(raw,symbol):
    if not isinstance(raw,dict) or raw.get('symbol')!=symbol or symbol not in ASSETS:
        raise CheckError('asset_identity_mismatch')
    asset_class=raw.get('class',raw.get('asset_class'))
    if (asset_class!='us_equity' or ('class' in raw and 'asset_class' in raw and raw['class']!=raw['asset_class'])
            or not isinstance(raw.get('status'),str) or type(raw.get('tradable')) is not bool
            or type(raw.get('fractionable')) is not bool):
        raise CheckError('asset_metadata_unverified')
    result={'symbol':symbol,'asset_class':asset_class,'status':raw['status'],
            'tradable':raw['tradable'],'fractionable':raw['fractionable']}
    for key in ('min_order_size','min_trade_increment','price_increment'):
        value=raw.get(key)
        if value is not None:
            try:
                value=number(value)
                if value<=0:
                    raise ValueError
            except (ValueError,ArithmeticError):
                raise CheckError('asset_increment_invalid') from None
        result[key]=fmt(value) if value is not None else None
    return result


def asset_eligible(asset):
    return asset['status']=='active' and asset['tradable'] is True


def quote_info(raw,symbol,now):
    if (not isinstance(raw,dict) or raw.get('symbol')!=symbol
            or raw.get('currency','USD')!='USD' or not isinstance(raw.get('quote'),dict)):
        raise CheckError('quote_identity_or_currency_mismatch')
    q=raw['quote']
    try:
        bid,ask,bsize,asize=(number(q[k]) for k in ('bp','ap','bs','as'))
        timestamp=utc(q.get('t'))
        if not D(0)<bid<ask or min(bsize,asize)<=0 or timestamp is None:
            raise ValueError
    except (ValueError,KeyError,ArithmeticError):
        raise CheckError('quote_prices_sizes_or_timestamp_invalid') from None
    spread=(ask-bid)/((ask+bid)/2)*100
    age=(now-timestamp).total_seconds()
    reasons=[]
    if age<0 or age>MAX_QUOTE_AGE:
        reasons.append('quote_stale_or_future')
    if spread>MAX_SPREAD_PCT:
        reasons.append('quote_spread_over_limit')
    return {'symbol':symbol,'feed':'iex','currency':'USD','bid':fmt(bid),'ask':fmt(ask),
            'bid_size':fmt(bsize),'ask_size':fmt(asize),'timestamp_utc':timestamp.isoformat(),
            'age_seconds':round(age,3),'spread_pct':fmt(spread.quantize(D('0.000001'))),
            'quote_usable_for_preview':not reasons,'block_reasons':reasons}


def reconciliation_id(proposal):
    key=dedup_key(proposal['symbol'],proposal['bar_date'])
    if proposal.get('dedup_key')!=key:
        raise CheckError('proposal_key_invalid')
    return 'tp-p-'+key[:40]


def order_observation(raw,client_id,symbol):
    if raw is None:
        return {'client_order_id_reference':client_id,'lookup_status':'NOT_FOUND_AT_QUERY',
                'broker_order_observed':False}
    if (not isinstance(raw,dict) or raw.get('client_order_id')!=client_id
            or raw.get('symbol')!=symbol or not isinstance(raw.get('status'),str) or not raw['status'].strip()):
        raise CheckError('broker_order_identity_unverified')
    if raw.get('side') not in ('buy','sell'):
        raise CheckError('broker_order_identity_unverified')
    # Campos seleccionados; no devolver objetos completos ni información de cuenta.
    fields={'client_order_id_reference':client_id,'lookup_status':'ORDER_FOUND',
            'broker_order_observed':True,'broker_order_status':raw['status'],'side':raw['side']}
    for k in ('filled_qty','filled_avg_price'):
        try:
            value=number(raw[k]) if raw.get(k) is not None else None
            if value is not None and value<0:
                raise ValueError
            fields[k]=fmt(value) if value is not None else None
        except (ValueError,ArithmeticError):
            raise CheckError('broker_order_data_invalid') from None
    return fields


def step_for(asset):
    explicit=asset['min_trade_increment']
    if asset['fractionable']:
        step=number(explicit) if explicit is not None else QTY_STEP
        # Usa el incremento declarado o una precisión conservadora por defecto.
        # Si un paso declarado divide exactamente una millonésima, usa esta última.
        step=max(step,QTY_STEP) if step<=QTY_STEP and QTY_STEP%step==0 else step
        if step<D('0.00000001') or step.normalize().as_tuple().exponent < -8:
            raise CheckError('quantity_increment_unsupported')
        return step
    if explicit is not None and number(explicit)%1!=0:
        # Una acción entera satisface un incremento fraccional solo si es múltiplo.
        inc=number(explicit)
        if D(1)%inc!=0:
            raise CheckError('quantity_increment_unsupported')
        return D(1)
    return max(D(1),number(explicit)) if explicit is not None else D(1)


def qty_floor(value,step):
    return (value/step).to_integral_value(rounding=ROUND_DOWN)*step


def entry_size(proposal,signal,internal,fresh_plan,asset,quote):
    try:
        previous=proposal['evidence']['reference_estimate']
        base=min(internal['equity'],CAPITAL_CAP)
        ask,bid=number(quote['ask']),number(quote['bid'])
        reference=number(signal['latest_indicators']['close'])
        atr=number(signal['latest_indicators']['atr14'])
        if reference<=0 or atr<=0:
            raise CheckError('historical_indicators_invalid')
        if abs(ask/reference-1)*100>MAX_DRIFT_PCT:
            raise CheckError('price_drift_over_limit')
        distance=ATR_MULTIPLE*atr
        estimated_fill=ask*(1+SLIP)
        stop=estimated_fill-distance
        if not D(0)<stop<bid:
            raise CheckError('stop_distance_invalid_at_quote')
        entry_unit=estimated_fill*(1+FEE)
        exit_unit=stop*(1-SLIP)*(1-FEE)
        risk_unit=entry_unit-exit_unit
        risk_budget=down(min(base*RISK_FRACTION,number(previous['risk_budget_usd']),
                             number(fresh_plan['risk_budget_usd'])))
        cap=down(min(internal['cash'],internal['buying_power'],base*POSITION_FRACTION,
                     base*EXPOSURE_FRACTION-internal['exposure'],number(previous['notional_cap_usd']),
                     number(fresh_plan['notional_cap_usd'])))
        if risk_unit<=0 or risk_budget<=0 or cap<MIN_NOTIONAL:
            raise CheckError('insufficient_size_budget')
        step=step_for(asset)
        qty=qty_floor(min(cap/entry_unit,risk_budget/risk_unit,number(quote['ask_size'])),step)
        minimum=number(asset['min_order_size']) if asset['min_order_size'] is not None else step
        total=up(qty*entry_unit)
        loss=up(qty*risk_unit)
        if qty<max(step,minimum) or qty*entry_unit<MIN_NOTIONAL or total>cap or loss>risk_budget:
            raise CheckError('size_below_minimum_or_over_budget')
        return {'direction':'ENTRY_REVIEW','estimated_quantity':fmt(qty),'estimated_cost_usd':fmt(total),
                'maximum_cost_budget_usd':fmt(cap),'reference_ask_usd':fmt(ask),
                'estimated_entry_price_with_slippage_usd':fmt(estimated_fill),
                'illustrative_stop_reference_usd':fmt(stop),'estimated_loss_at_stop_usd':fmt(loss),
                'risk_budget_usd':fmt(risk_budget),'quantity_step_assumed':fmt(step),
                'hypothetical_fee_bps_per_side':5,'hypothetical_slippage_bps_per_side':10,
                'broker_quantity_validation_complete':False,'stop_order_created':False}
    except CheckError:
        raise
    except (ValueError,KeyError,TypeError,AttributeError,ArithmeticError):
        raise CheckError('sizing_inputs_invalid') from None


def exit_size(symbol,internal,asset,quote):
    try:
        qty=internal['held'][symbol]['quantity']
        step=step_for(asset)
        minimum=number(asset['min_order_size']) if asset['min_order_size'] is not None else step
        if qty<max(step,minimum) or qty_floor(qty,step)!=qty:
            raise CheckError('held_quantity_not_supported')
        if qty>number(quote['bid_size']):
            raise CheckError('visible_bid_size_insufficient')
        bid=number(quote['bid'])
        return {'direction':'EXIT_REVIEW','observed_long_quantity':fmt(qty),
                'estimated_net_proceeds_usd':fmt(down(qty*bid*(1-SLIP)*(1-FEE))),
                'reference_bid_usd':fmt(bid),'available_to_sell_verified':False,
                'broker_quantity_validation_complete':False}
    except CheckError:
        raise
    except (ValueError,KeyError,TypeError,ArithmeticError):
        raise CheckError('exit_position_unverified') from None
