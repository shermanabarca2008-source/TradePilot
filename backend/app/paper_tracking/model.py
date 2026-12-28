"""Validación y proyección de estados acumulados, no contabilidad ni recomendaciones."""
from decimal import Decimal as D, ROUND_HALF_UP
from datetime import timedelta
from app.risk.policy import number,fmt
from app.risk.engine import utc
from app.paper_submission.model import (SubmissionError,observe,validate_payload,
                                        require,TERMINAL_BROKER)

KNOWN=frozenset({'new','partially_filled','filled','done_for_day','canceled','expired',
                 'replaced','pending_cancel','pending_replace','accepted','pending_new',
                 'accepted_for_bidding','stopped','rejected','suspended','calculated'})
REVIEW=frozenset({'replaced','pending_replace','stopped','suspended','calculated'})
ZERO_ONLY=frozenset({'new','accepted','pending_new','accepted_for_bidding','rejected'})

def flags():
    return {'mode':'paper','provider':'Alpaca','broker_read_only':True,
            'order_execution_enabled':False,'live_trading_enabled':False,
            'automatic_execution_enabled':False,'stop_order_created':False,
            'profitability_validated':False,'push_notification_sent':False}

def money(val):
    return fmt(val.quantize(D('0.01'),rounding=ROUND_HALF_UP))

def validate_observation(raw,order,approved_at,now):
    """Verifica identidad del payload, acumulados y tiempos del bróker."""
    try:
        validate_payload(order)
        obs=observe(raw,order)
        status=obs['broker_status']
        require(status in KNOWN,'unknown_broker_status')
        require(raw.get('asset_class')=='us_equity','broker_asset_class_mismatch')
        require((raw.get('replaces') in (None,'') and raw.get('replaced_by') in (None,''))
                or status=='replaced','replacement_requires_manual_review')
        qty=number(obs['filled_qty'])
        total=number(order['qty'])
        require(status!='partially_filled' or D(0)<qty<total,'invalid_partial_fill')
        require(status not in ZERO_ONLY or qty==0,'invalid_unfilled_status')
        created,updated=utc(raw.get('created_at')),utc(raw.get('updated_at'))
        approved=utc(approved_at)
        require(created is not None and updated is not None and approved is not None
                and approved-timedelta(seconds=60)<=created<=updated<=now+timedelta(seconds=5),
                'broker_timestamps_unverified')
        # La orden reemplazada no es terminal a efectos del bloqueo local.
        return {**obs,'broker_created_at_utc':created.isoformat(),
                'broker_updated_at_utc':updated.isoformat()}
    except SubmissionError:
        raise
    except (ValueError,KeyError,TypeError,AttributeError,ArithmeticError):
        raise SubmissionError('tracking_observation_invalid') from None

def comparable(obs):
    return (obs['broker_order_id'],obs['broker_status'],number(obs['filled_qty']),
            number(obs['filled_avg_price']) if obs.get('filled_avg_price') is not None else D(0))

def progress(old,new,latest):
    """No admite retrocesos de cantidad, identidad, tiempo o cambios con mismo timestamp."""
    try:
        if old:
            a,b=comparable(old),comparable(new)
            require(a[0]==b[0],'broker_order_identity_changed')
            require(a[2]<=b[2],'broker_fill_regressed')
            require(a[2]!=b[2] or a[3]==b[3],'fill_average_changed_without_quantity')
            require(a[2]*a[3]<=b[2]*b[3]+D('0.01'),'gross_filled_notional_regressed')
            require(a[1] not in TERMINAL_BROKER or a==b,'terminal_observation_changed')
        if latest:
            a,b=comparable(latest),comparable(new)
            t0,t1=utc(latest['broker_updated_at_utc']),utc(new['broker_updated_at_utc'])
            require(t0 is not None and t1 is not None and t1>=t0,'broker_update_regressed')
            require(t1!=t0 or a==b,'same_timestamp_conflict')
            require(latest['broker_created_at_utc']==new['broker_created_at_utc'],
                    'broker_created_at_changed')
            require(a[0]==b[0] and a[2]<=b[2],'tracking_observation_regressed')
            require(a[2]!=b[2] or a[3]==b[3],'fill_average_changed_without_quantity')
            # Redondeo de promedio puede afectar diferencias diminutas; no inventamos fills individuales.
            require(a[2]*a[3]<=b[2]*b[3]+D('0.01'),'gross_filled_notional_regressed')
        return
    except SubmissionError:
        raise
    except (KeyError,ValueError,ArithmeticError,TypeError):
        raise SubmissionError('tracking_progress_invalid') from None

def order_metrics(row):
    """Métricas de la última observación conservada, incluso si la orden sigue abierta."""
    order=row['order']
    total=number(order['qty'])
    obs=row.get('observation')
    if not obs:
        state='ABORTED_BEFORE_SEND' if row['state']=='ABORTED_BEFORE_SEND' else 'PENDING_RECONCILIATION'
        return {'lifecycle':state,'broker_status':None,'requested_qty':fmt(total),
                'filled_qty':None,'remaining_qty':None,'progress_pct':None,
                'gross_observed_usd':None,'partial_execution_observed':False,
                'average_fill_price_usd':None}
    qty=number(obs['filled_qty'])
    avg=number(obs['filled_avg_price']) if obs.get('filled_avg_price') is not None else None
    status=obs['broker_status']
    require(D(0)<=qty<=total and (qty==0 or avg is not None and avg>0),'local_fill_invalid')
    partial=D(0)<qty<total
    if status in TERMINAL_BROKER and obs.get('terminal') is True:
        state='COMPLETE' if status=='filled' else ('PARTIAL_TERMINAL' if qty>0 else 'TERMINAL_NO_FILL')
    elif status in REVIEW or status not in KNOWN:
        state='MANUAL_REVIEW'
    elif partial:
        state='PARTIAL_OPEN'
    else:
        state='OPEN'
    return {'lifecycle':state,'broker_status':status,'requested_qty':fmt(total),
            'filled_qty':fmt(qty),'remaining_qty':fmt(total-qty),
            'progress_pct':money(qty/total*100),
            'gross_observed_usd':money(qty*(avg or D(0))),
            'partial_execution_observed':partial,
            'average_fill_price_usd':fmt(avg) if avg is not None else None}

def aggregate(rows):
    from collections import Counter
    states=Counter()
    buy=sell=D(0)
    partial=verified=0
    for row in rows:
        m=order_metrics(row)
        states[m['lifecycle']]+=1
        if m['partial_execution_observed']:
            partial+=1
        if m['filled_qty'] is not None:
            verified+=1
            obs=row['observation']
            gross=number(obs['filled_qty'])*(number(obs['filled_avg_price']) if obs.get('filled_avg_price') is not None else D(0))
            if row['order']['side']=='buy':
                buy+=gross
            else:
                sell+=gross
    return {'submission_count':len(rows),'unresolved_count':sum(r['blocks_new_submissions'] for r in rows),
            'orders_with_observation':verified,'orders_with_partial_execution':partial,
            'lifecycle_counts':dict(states),
            'observed_gross_buys_usd':money(buy),'observed_gross_sells_usd':money(sell),
            'gross_observations_are_not_profit':True,'realized_pnl_usd':None,
            'fees_verified':False,'scope':'local_submissions_latest_observation_only'}
