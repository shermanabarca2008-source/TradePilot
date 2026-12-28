"""Proyección validada de datos Paper. P/L del proveedor y variaciones brutas separados."""
from datetime import datetime,timezone,timedelta,date
from decimal import Decimal as D
import re
from app.risk.policy import number,fmt
from app.paper_submission.model import SubmissionError,require
from app.paper_submission.client import fingerprint
from .fifo import money,pct

HISTORY_PARAMS={'period':'1M','timeframe':'1D','cashflow_types':'ALL'}
MAX_POINTS=40

def account_projection(raw):
    try:
        account=fingerprint(raw)
        require(isinstance(raw['status'],str) and re.fullmatch(r'[A-Z_]{1,40}',raw['status']),
                'account_status_unverified')
        keys=('cash','equity','last_equity','buying_power','long_market_value','short_market_value')
        vals={k:number(raw[k]) for k in keys}
        equity=vals['equity']
        # El informe es descriptivo; no se utiliza para autorizar operaciones.
        require(vals['long_market_value']>=0 and vals['short_market_value']<=0,
                'account_market_values_invalid')
        require(abs(vals['cash']+vals['long_market_value']+vals['short_market_value']-equity)
                <=max(D('0.50'),abs(equity)*D('0.005')),'account_values_inconsistent')
        result={k+'_usd':fmt(v) for k,v in vals.items()}
        result['status']=raw['status']
        result['currency']='USD'
        target=D(300)
        result['initial_reference_usd']='300'
        result['equity_minus_reference_usd']=money(equity-target)
        result['equity_change_vs_reference_pct']=pct((equity/target-1)*100)
        result['raw_equity_change_vs_previous_close_usd']=money(equity-vals['last_equity'])
        result['raw_equity_change_vs_previous_close_pct']=(pct((equity/vals['last_equity']-1)*100)
                                                            if vals['last_equity']>0 else None)
        result['equity_comparison_is_not_investment_return']=True
        result['initial_reference_balance_verified']=False
        return account,result
    except SubmissionError:
        raise
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        raise SubmissionError('paper_account_report_invalid') from None

def nullable(value):
    return number(value) if value is not None else None

def text_num(value,percent=False):
    return (pct(value*100) if percent else fmt(value)) if value is not None else None

def project_history(raw,now):
    """Solo ventana diaria acotada. Conserva huecos y datos de flujo, no rellena."""
    try:
        require(isinstance(raw,dict) and raw['timeframe']=='1D','portfolio_timeframe_invalid')
        columns=[raw[k] for k in ('timestamp','equity','profit_loss','profit_loss_pct')]
        require(all(isinstance(col,list) for col in columns),'portfolio_columns_invalid')
        n=len(columns[0])
        require(n<=MAX_POINTS and all(len(col)==n for col in columns),'portfolio_columns_mismatch')
        base=nullable(raw['base_value'])
        asof=raw.get('base_value_asof')
        if asof is not None:
            require(isinstance(asof,str) and date.fromisoformat(asof).isoformat()==asof
                    and date.fromisoformat(asof)<=now.date(),'portfolio_baseline_date_invalid')
        flows=raw.get('cashflow')
        require(flows is None or isinstance(flows,dict) and len(flows)<=80,'portfolio_cashflows_invalid')
        parsed={}
        for k,values in (flows or {}).items():
            require(isinstance(k,str) and re.fullmatch(r'[A-Z0-9_]{1,30}',k)
                    and isinstance(values,list) and len(values)==n,'portfolio_cashflow_columns_invalid')
            parsed[k]=[nullable(v) for v in values]
        rows=[]
        prev=None
        for i,ts in enumerate(columns[0]):
            require(type(ts) is int,'portfolio_timestamp_invalid')
            t=datetime.fromtimestamp(ts,timezone.utc)
            require((prev is None or t>prev)
                    and now-timedelta(days=45)<=t<=now+timedelta(minutes=5),'portfolio_timestamp_invalid')
            prev=t
            eq,pnl,ratio=(nullable(col[i]) for col in columns[1:])
            rows.append({'timestamp_utc':t.isoformat(),'equity_usd':text_num(eq),
                         'provider_profit_loss_usd':text_num(pnl),
                         'provider_profit_loss_pct':text_num(ratio,True),
                         'cashflow_by_type':{k:text_num(values[i]) for k,values in parsed.items()}})
        valued=[r for r in rows if r['equity_usd'] is not None]
        funded_index=next((i for i,r in enumerate(rows) if r['equity_usd'] is not None
                           and number(r['equity_usd'])>0),None)
        funded=rows[funded_index:] if funded_index is not None else []
        valid=[r for r in funded if r['equity_usd'] is not None]
        drawdown=change=None
        if len(valid)>=2:
            first=number(valid[0]['equity_usd'])
            peak=first
            worst=D(0)
            for row in valid:
                equity=number(row['equity_usd'])
                peak=max(peak,equity)
                worst=max(worst,(peak-equity)/peak*100)
            drawdown=pct(worst)
            change=pct((number(valid[-1]['equity_usd'])/first-1)*100)
        nonzero=sum(v is not None and v!=0 for values in parsed.values() for v in values)
        complete_cashflow_fields=flows is not None and all(v is not None for vals in parsed.values() for v in vals)
        latest=valued[-1] if valued else None
        return {'status':'HISTORY_AVAILABLE' if valued else 'NO_VALUED_HISTORY',
                'period_requested':'1M','timeframe':'1D','base_value_usd':text_num(base),
                'base_value_asof':asof,'point_count':n,'valued_point_count':len(valued),
                'missing_equity_points':n-len(valued),'latest_valued_point':latest,
                'raw_sampled_equity_change_pct':change,
                'raw_sampled_equity_drawdown_pct':drawdown,
                'drawdown_is_not_cashflow_adjusted':True,
                'cashflow_fields_present':flows is not None,
                'cashflow_fields_complete':complete_cashflow_fields,
                'nonzero_cashflow_entries':nonzero if flows is not None else None,
                'cashflow_types_returned':sorted(parsed),
                'provider_pnl_as_reported_not_independently_verified':True,
                'cashflow_adjusted_portfolio_return_pct':None,
                'performance_validated':False,'points':rows}
    except SubmissionError:
        raise
    except (ValueError,KeyError,TypeError,AttributeError,ArithmeticError,OverflowError,OSError):
        raise SubmissionError('portfolio_history_invalid') from None
