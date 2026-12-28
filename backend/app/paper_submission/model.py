"""Construye una orden limitada inmutable a partir de una validación interna."""
from datetime import timedelta
from decimal import Decimal as D, ROUND_DOWN, ROUND_UP
import re
from app.paper_proposals.model import ASSETS, dedup_key
from app.paper_preflight.checks import step_for, qty_floor, SLIP, FEE, CheckError
from app.risk.policy import number, fmt, up, MIN_NOTIONAL, CAPITAL_CAP, POSITION_FRACTION
from app.risk.engine import utc

TERMINAL_BROKER = frozenset({'filled','canceled','expired','rejected'})
ID_RE = re.compile(r'tp-p-[0-9a-f]{40}')
APPROVAL_SECONDS = 25
MIN_SEND_SECONDS = 3

class SubmissionError(Exception):
    def __init__(self,reason):
        super().__init__(reason)
        self.reason=reason

def require(condition,reason):
    if not condition:
        raise SubmissionError(reason)

def price_step(asset):
    tick=D('0.01')  # Solo precios >= 1 USD en esta etapa.
    declared=asset.get('price_increment')
    if declared is not None:
        v=number(declared)
        require(v>0,'price_increment_invalid')
        if v>=tick and v%tick==0:
            tick=v
        elif tick%v!=0:
            raise SubmissionError('price_increment_not_supported')
    return tick

def price_round(value,step,rounding):
    return (value/step).to_integral_value(rounding=rounding)*step

def validate_payload(order):
    """Valida también en el adaptador de escritura: no URL ni parámetros arbitrarios."""
    try:
        require(isinstance(order,dict) and set(order)=={'symbol','qty','side','type',
            'time_in_force','limit_price','extended_hours','client_order_id'},'order_fields_invalid')
        require(order['symbol'] in ASSETS and order['side'] in ('buy','sell')
                and order['type']=='limit' and order['time_in_force']=='day'
                and order['extended_hours'] is False,'order_type_not_allowed')
        require(isinstance(order['client_order_id'],str)
                and ID_RE.fullmatch(order['client_order_id']) is not None,'order_id_invalid')
        require(all(isinstance(order[k],str) for k in ('qty','limit_price')),'order_numbers_invalid')
        qty,price=number(order['qty']),number(order['limit_price'])
        require(qty>0 and qty.normalize().as_tuple().exponent>=-8
                and price>=1 and price% D('0.01')==0,'order_numbers_invalid')
        # Presupuesto absoluto de entrada. Incluye reserva hipotética de costes.
        if order['side']=='buy':
            require(up(qty*price*(1+FEE))<=CAPITAL_CAP*POSITION_FRACTION
                    and qty*price>=MIN_NOTIONAL,'entry_absolute_budget_invalid')
        return order
    except SubmissionError:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        raise SubmissionError('order_payload_invalid') from None

def make_draft(p,check,now):
    """No acepta cantidad ni precio del usuario, y no convierte el preflight en autorización."""
    try:
        require(check['status']=='CHECKS_PASS_REVIEW_ONLY','preflight_blocked')
        require(check['mode']=='paper' and check['market_session_verified'] is True
                and all(check.get(k) is False for k in ('execution_authorized','submitted_to_broker',
                       'live_trading_enabled','order_execution_enabled')),'preflight_flags_invalid')
        require(p['state']=='ACKNOWLEDGED' and p['mode']=='paper'
                and check['proposal_id']==p['id'] and check['symbol']==p['symbol']
                and check['last_bar_date']==p['bar_date'],'proposal_mismatch')
        key=dedup_key(p['symbol'],p['bar_date'])
        client_id='tp-p-'+key[:40]
        require(p['dedup_key']==key and check['reconciliation']['client_order_id_reference']==client_id
                and check['reconciliation']['broker_order_observed'] is False
                and check['reconciliation']['lookup_status']=='NOT_FOUND_AT_QUERY','order_identity_unverified')
        deadline=utc(check['diagnostic_valid_until_utc'])
        checked=utc(check['checked_at_utc'])
        require(deadline is not None and checked is not None and checked<=now<deadline,
                'preflight_expired')
        a,q,s=check['asset'],check['quote'],check['sizing_estimate']
        require(a['symbol']==q['symbol']==p['symbol'] and a['asset_class']=='us_equity'
                and a['tradable'] is True and a['status']=='active'
                and type(a['fractionable']) is bool and q['feed']=='iex'
                and q['quote_usable_for_preview'] is True and not q['block_reasons']
                and q['currency']=='USD' and s['direction']==p['direction'],'instrument_unverified')
        ask,bid=number(q['ask']),number(q['bid'])
        require(D(1)<=bid<ask,'price_below_one_or_invalid')
        step=price_step(a)
        qty_step=step_for(a)
        minimum=number(a['min_order_size']) if a.get('min_order_size') is not None else qty_step
        if p['direction']=='ENTRY_REVIEW':
            require(check['fresh_strategy_hypothesis']=='BULLISH','strategy_mismatch')
            qty=number(s['estimated_quantity'])
            limit=price_round(min(ask*(1+SLIP),
                                    number(s['estimated_entry_price_with_slippage_usd'])),step,ROUND_DOWN)
            require(ask<=limit and qty<=number(q['ask_size']),'limit_or_size_infeasible')
            cost=up(qty*limit*(1+FEE))
            require(cost<=number(s['maximum_cost_budget_usd'])
                    and number(s['estimated_loss_at_stop_usd'])<=number(s['risk_budget_usd']),
                    'entry_budget_exceeded')
            side='buy'
        elif p['direction']=='EXIT_REVIEW':
            require(check['fresh_strategy_hypothesis']=='BEARISH','strategy_mismatch')
            qty=number(s['observed_long_quantity'])
            limit=price_round(bid*(1-SLIP),step,ROUND_UP)
            require(limit<=bid and qty<=number(q['bid_size']),'limit_or_size_infeasible')
            cost=None
            side='sell'
        else:
            raise SubmissionError('direction_not_allowed')
        require(qty>=max(minimum,qty_step) and qty_floor(qty,qty_step)==qty
                and (a['fractionable'] or qty==qty.to_integral_value()),'quantity_not_supported')
        order=validate_payload({'symbol':p['symbol'],'qty':fmt(qty),'side':side,'type':'limit',
              'time_in_force':'day','limit_price':fmt(limit),'extended_hours':False,
              'client_order_id':client_id})
        return {'proposal_id':p['id'],'dedup_key':key,'order':order,'quantity_step':fmt(qty_step),
                'minimum_quantity':fmt(minimum),'price_step':fmt(step),
                'bid':fmt(bid),'ask':fmt(ask),'diagnostic_valid_until_utc':deadline.isoformat(),
                'approval_deadline_utc':min(now+timedelta(seconds=APPROVAL_SECONDS),deadline).isoformat(),
                'maximum_estimated_cost_usd':fmt(cost) if cost is not None else None,
                'illustrative_stop_reference_usd':s.get('illustrative_stop_reference_usd'),
                'stop_order_created':False,'mode':'paper','live_trading_enabled':False}
    except SubmissionError:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError,CheckError):
        raise SubmissionError('preflight_response_invalid') from None

def revalidate(draft,fresh,now):
    """Mantiene exactamente los parámetros autorizados; no aumenta ni sustituye."""
    try:
        a,b=draft['order'],fresh['order']
        require(draft['proposal_id']==fresh['proposal_id'] and draft['dedup_key']==fresh['dedup_key']
                and all(a[k]==b[k] for k in a if k not in ('qty','limit_price')),'fresh_order_mismatch')
        qty,limit=number(a['qty']),number(a['limit_price'])
        newqty,newlimit=number(b['qty']),number(b['limit_price'])
        step=number(fresh['quantity_step'])
        require(qty>=number(fresh['minimum_quantity']) and qty_floor(qty,step)==qty
                and limit%number(fresh['price_step'])==0,'fresh_increment_mismatch')
        if a['side']=='buy':
            require(qty<=newqty and number(fresh['ask'])<=limit<=newlimit,
                    'fresh_quote_or_quantity_changed')
            cap=number(fresh['maximum_estimated_cost_usd'])
            require(up(qty*limit*(1+FEE))<=cap,'fresh_budget_changed')
        else:
            require(qty==newqty and newlimit<=limit<=number(fresh['bid']),
                    'fresh_quote_or_quantity_changed')
        expires=utc(fresh['diagnostic_valid_until_utc'])
        require(expires is not None and (expires-now).total_seconds()>=MIN_SEND_SECONDS,
                'fresh_preflight_expired')
        return expires
    except SubmissionError:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        raise SubmissionError('fresh_order_invalid') from None

def observe(raw,order):
    """Concilia solo si coinciden ID, símbolo, lado, tipo, cantidad y precio."""
    try:
        require(isinstance(raw,dict) and all(raw.get(k)==order[k] for k in
                ('client_order_id','symbol','side','time_in_force')),'broker_order_mismatch')
        require(raw.get('type',raw.get('order_type'))=='limit'
                and (raw.get('order_type','limit')=='limit')
                and raw.get('extended_hours') is False
                and number(raw['qty'])==number(order['qty'])
                and number(raw['limit_price'])==number(order['limit_price']),
                'broker_order_mismatch')
        require(isinstance(raw.get('id'),str) and 0<len(raw['id'])<=100
                and isinstance(raw.get('status'),str) and re.fullmatch(r'[a-z_]{1,40}',raw['status']),
                'broker_status_unverified')
        status=raw['status']
        qty=number(raw['filled_qty'])
        require(D(0)<=qty<=number(order['qty']),'broker_fill_invalid')
        require(status!='filled' or qty==number(order['qty']),'broker_fill_invalid')
        avg=number(raw['filled_avg_price']) if raw.get('filled_avg_price') is not None else None
        require((qty==0 and (avg is None or avg==0)) or (qty>0 and avg is not None and avg>0),
                'broker_fill_invalid')
        if qty>0:
            # Comparación con pequeña tolerancia de redondeo de promedio.
            limit=number(order['limit_price'])
            require(avg<=limit+D('0.0001') if order['side']=='buy' else avg>=limit-D('0.0001'),
                    'broker_fill_price_mismatch')
        return {'broker_order_id':raw['id'],'broker_status':status,'filled_qty':fmt(qty),
                'filled_avg_price':fmt(avg) if avg is not None else None,
                'terminal':status in TERMINAL_BROKER}
    except SubmissionError:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        raise SubmissionError('broker_order_response_invalid') from None

def envelope(**fields):
    return {'mode':'paper','live_trading_enabled':False,'automatic_execution_enabled':False,
            'stop_order_created':False,'push_notification_sent':False,
            'risk_validated':False,'backtest_validated':False,**fields}
