"""Estimación local FIFO por promedios de órdenes terminales, nunca P&L fiscal."""
from collections import defaultdict,deque
from decimal import Decimal as D, ROUND_HALF_UP
from app.risk.policy import number,fmt
from app.paper_submission.model import SubmissionError,require,validate_payload,TERMINAL_BROKER

def money(value):
    return fmt(value.quantize(D('0.01'),rounding=ROUND_HALF_UP))

def pct(value):
    return fmt(value.quantize(D('0.0001'),rounding=ROUND_HALF_UP))

def terminal_fill(row):
    """Solo órdenes terminales coherentes de la base local, incluida cancelada parcial."""
    try:
        order=validate_payload(row['order'])
        state=row['state']
        blocked=row.get('blocks_new_submissions')
        require(type(blocked) is bool,'local_submission_state_invalid')
        if state=='ABORTED_BEFORE_SEND':
            require(not blocked and row.get('observation') is None,'aborted_submission_inconsistent')
            return None
        if blocked:
            return None
        obs=row.get('observation')
        require(state=='OBSERVED' and isinstance(obs,dict)
                and obs.get('terminal') is True and obs.get('broker_status') in TERMINAL_BROKER
                and isinstance(obs.get('broker_order_id'),str) and bool(obs['broker_order_id']),
                'local_terminal_observation_invalid')
        qty,requested=number(obs['filled_qty']),number(order['qty'])
        require(D(0)<=qty<=requested,'local_fill_quantity_invalid')
        status=obs['broker_status']
        require(status!='filled' or qty==requested,'local_filled_quantity_inconsistent')
        require(status!='rejected' or qty==0,'local_rejected_quantity_inconsistent')
        avg=number(obs['filled_avg_price']) if obs.get('filled_avg_price') is not None else None
        require((qty==0 and (avg is None or avg==0)) or (qty>0 and avg is not None and avg>0),
                'local_fill_average_invalid')
        if qty:
            limit=number(order['limit_price'])
            require(avg<=limit+D('0.0001') if order['side']=='buy' else avg>=limit-D('0.0001'),
                    'local_fill_limit_mismatch')
        return {'qty':qty,'price':avg or D(0),'side':order['side'],'symbol':order['symbol'],
                'order_id':obs['broker_order_id'],'broker_status':status}
    except SubmissionError:
        raise
    except (TypeError,KeyError,ValueError,AttributeError,ArithmeticError):
        raise SubmissionError('local_fill_invalid') from None

def fifo_report(rows):
    """Orden local de reserva: en estas fases solo se permite una orden no terminal."""
    lots=defaultdict(deque)
    unmatched=defaultdict(lambda:D(0))
    sales=[]
    seen_ids=set()
    seen_orders=set()
    observed_buys=observed_sells=D(0)
    matched_cost=matched_proceeds=D(0)
    gains=losses=D(0)
    wins=losing=even=0
    count=terminal_count=unresolved=ignored_after_unresolved=0
    earlier_unresolved=False
    errors=[]
    # Validar IDs y ordenar por reserva durable; no usar timestamp local de consulta.
    for row in rows:
        require(isinstance(row,dict) and type(row.get('id')) is int and row['id']>0
                and row['id'] not in seen_ids,'local_submission_id_invalid')
        seen_ids.add(row['id'])
    for row in sorted(rows,key=lambda r:r['id']):
        if row.get('blocks_new_submissions') is True:
            unresolved+=1
            earlier_unresolved=True
            continue
        try:
            fill=terminal_fill(row)
        except SubmissionError as exc:
            errors.append({'submission_id':row['id'],'reason':exc.reason})
            earlier_unresolved=True
            continue
        if fill is None:
            continue
        terminal_count+=1
        if fill['order_id'] in seen_orders:
            errors.append({'submission_id':row['id'],'reason':'duplicate_broker_order_identity'})
            earlier_unresolved=True
            continue
        seen_orders.add(fill['order_id'])
        if earlier_unresolved:
            ignored_after_unresolved+=1
            continue  # no formar lotes después de un hueco incierto
        qty,price,symbol=fill['qty'],fill['price'],fill['symbol']
        if qty==0:
            continue
        count+=1
        if fill['side']=='buy':
            observed_buys+=qty*price
            lots[symbol].append([qty,price,row['id']])
            continue
        observed_sells+=qty*price
        remaining=qty
        cost=D(0)
        matches=[]
        while remaining>0 and lots[symbol]:
            lot=lots[symbol][0]
            take=min(remaining,lot[0])
            cost+=take*lot[1]
            matches.append({'buy_submission_id':lot[2],'quantity':fmt(take),
                            'gross_cost_usd':money(take*lot[1])})
            lot[0]-=take
            remaining-=take
            if lot[0]==0:
                lots[symbol].popleft()
        matched=qty-remaining
        proceeds=matched*price
        pnl=proceeds-cost
        if remaining:
            unmatched[symbol]+=remaining
        if matched:
            matched_cost+=cost
            matched_proceeds+=proceeds
        # Tasa de aciertos y factor de beneficio solo de ventas totalmente emparejadas.
        if remaining==0:
            if pnl>0:
                wins+=1
                gains+=pnl
            elif pnl<0:
                losing+=1
                losses-=pnl
            else:
                even+=1
        sales.append({'sell_submission_id':row['id'],'symbol':symbol,
                      'sold_quantity':fmt(qty),'matched_quantity':fmt(matched),
                      'unmatched_quantity':fmt(remaining),'average_sell_price_usd':fmt(price),
                      'matched_gross_cost_usd':money(cost) if matched else None,
                      'matched_gross_proceeds_usd':money(proceeds) if matched else None,
                      'matched_gross_pnl_usd':money(pnl) if matched else None,
                      'matched_return_on_cost_pct':pct(pnl/cost*100) if cost>0 else None,
                      'fully_matched':remaining==0,'lots':matches})
    inventory=[]
    for symbol in sorted(lots):
        qty=sum((r[0] for r in lots[symbol]),D(0))
        if qty:
            cost=sum((r[0]*r[1] for r in lots[symbol]),D(0))
            inventory.append({'symbol':symbol,'local_remaining_qty':fmt(qty),
                              'local_gross_cost_usd':money(cost),
                              'unrealized_pnl_usd':None})
    full_sales=wins+losing+even
    reasons=[]
    if unresolved:
        reasons.append('unresolved_submissions_excluded')
    if unmatched:
        reasons.append('unmatched_sells_missing_local_cost_basis')
    if errors:
        reasons.append('local_order_data_invalid_or_duplicate')
    if ignored_after_unresolved:
        reasons.append('orders_after_uncertain_history_excluded')
    if matched_cost==0:
        reasons.append('no_matched_closed_sales')
    complete=not reasons
    result=matched_proceeds-matched_cost
    return {'status':'LOCAL_GROSS_ESTIMATE' if complete else 'PARTIAL_OR_INSUFFICIENT_DATA',
            'scope':'tradepilot_terminal_order_averages_fifo_not_account_wide',
            'submission_count':len(rows),'terminal_order_count':terminal_count,
            'terminal_orders_with_fills_used':count,'unresolved_count':unresolved,
            'ignored_after_uncertain_count':ignored_after_unresolved,'data_issue_count':len(errors),
            'data_issues':errors[:20],'limitations':reasons,
            'gross_buy_notional_used_usd':money(observed_buys),
            'gross_sell_notional_used_usd':money(observed_sells),
            'matched_gross_cost_usd':money(matched_cost),
            'matched_gross_proceeds_usd':money(matched_proceeds),
            'matched_gross_pnl_usd':money(result) if matched_cost else None,
            'matched_return_on_cost_pct':pct(result/matched_cost*100) if matched_cost else None,
            'complete_local_gross_pnl_estimate_usd':money(result) if complete else None,
            'fully_matched_sale_count':full_sales,'winning_sales':wins,
            'losing_sales':losing,'breakeven_sales':even,
            'win_rate_fully_matched_sales_pct':pct(D(wins)/D(full_sales)*100) if full_sales else None,
            'profit_factor_fully_matched_sales':pct(gains/losses) if losses>0 else None,
            'unmatched_sales_by_symbol':{s:fmt(q) for s,q in sorted(unmatched.items())},
            'local_inventory':inventory,'sales':sales,
            'net_realized_pnl_usd':None,'actual_fees_verified':False,
            'external_trades_verified':False,'actual_cost_basis_verified':False,
            'gross_result_is_not_portfolio_return':True,'profitable_strategy_validated':False}
