"""Reutiliza los diarios locales; sin llamadas a proveedores ni envío de órdenes."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from app.paper_performance.store import PerformanceStore
from app.paper_proposals.store import ProposalStore
from app.risk.policy import policy, number, fmt

PAGE=20

def utc_now():
    return datetime.now(timezone.utc)

def subset(obj, keys):
    if not isinstance(obj,dict):
        raise ValueError('invalid_local_report')
    return {key:obj[key] for key in keys}

def amount(value):
    return None if value is None else fmt(number(value))

def account_view(raw):
    if raw is None:
        return None
    return {**subset(raw,('status','currency')),
            **{key:amount(raw[key]) for key in ('equity_usd','cash_usd','buying_power_usd',
                                                'equity_minus_reference_usd')},
            'initial_reference_usd':amount(raw['initial_reference_usd'])}

def fifo_view(raw):
    if raw is None:
        return None
    return {**subset(raw,('status','submission_count','unresolved_count','sale_count',
                          'fully_matched_sale_count','limitations')),
            **{key:amount(raw[key]) for key in ('matched_gross_pnl_usd',
                'complete_local_gross_pnl_estimate_usd','win_rate_fully_matched_sales_pct',
                'profit_factor_fully_matched_sales')},
            'net_realized_pnl_usd':None,
            'recent_sales':[{**subset(row,('sell_submission_id','symbol','fully_matched')),
                **{k:amount(row[k]) for k in ('sold_quantity','matched_quantity','matched_gross_pnl_usd')}}
                for row in raw['recent_sales']]}

def history_view(raw):
    return {**subset(raw,('status','point_count','missing_equity_points')),
            'raw_sampled_equity_change_pct':amount(raw['raw_sampled_equity_change_pct']),
            'raw_sampled_equity_drawdown_pct':amount(raw['raw_sampled_equity_drawdown_pct']),
            'points':[{'timestamp_utc':p['timestamp_utc'],'equity_usd':amount(p['equity_usd'])}
                      for p in raw['points']]}

def proposal_view(raw):
    return {**subset(raw,('id','symbol','category','direction','state','bar_date','expires_at_utc')),
            'hypothesis':raw['evidence']['strategy_hypothesis'],
            'reason_codes':raw['evidence']['reason_codes']}

def order_view(raw):
    return {**subset(raw,('id','state','blocks_new_submissions','attention_required','updated_at_utc')),
            **subset(raw['order'],('symbol','side')),
            **subset(raw['metrics'],('lifecycle','broker_status')),
            **{k:amount(raw['metrics'][k]) for k in ('requested_qty','filled_qty','progress_pct')}}

def policy_view(raw):
    return subset(raw,('policy_version','paused','capital_cap_usd','equity_floor_usd',
                      'max_position_pct','max_total_exposure_pct','risk_budget_per_hypothesis_pct',
                      'max_decline_vs_previous_close_pct','max_positions','margin_allowed',
                      'shorts_allowed','limits_calibrated'))

class MobileStore(PerformanceStore):
    """Una única transacción SQLite para cartera, FIFO y órdenes."""
    def read_bundle(self):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            perf=self._bundle(db)
            report=perf['local_fifo']
            if report is not None:
                sales=report.pop('sales')
                report['sale_count']=len(sales)
                report['recent_sales']=list(reversed(sales[-10:]))
            rows=db.execute('SELECT * FROM paper_submissions ORDER BY id DESC LIMIT ?', (PAGE+1,)).fetchall()
            orders={'items':[], 'has_more':False}
            if perf['account_binding_consistent']:
                orders={'items':[self._view_tracking(db,r) for r in rows[:PAGE]], 'has_more':len(rows)>PAGE}
            return perf,orders

class DashboardService:
    def __init__(self,path=None,clock=utc_now,policy_fn=policy):
        self.path=Path(path) if path is not None else Path(__file__).resolve().parents[2]/'data'/'shadow_evaluations.sqlite3'
        self.clock=clock
        self.policy_fn=policy_fn
        self.performance=MobileStore(self.path,clock=lambda:clock().timestamp())
        self.proposals=ProposalStore(self.path,clock=lambda:clock().timestamp())

    def dashboard(self):
        risk=self.policy_fn()
        if not isinstance(risk['paused'],bool):
            raise ValueError('invalid_policy')
        # El listado conserva la expiración/pausa normal del diario de propuestas.
        proposals=self.proposals.list(risk['paused'],limit=PAGE)
        perf,orders=self.performance.read_bundle()
        binding=perf['account_binding_consistent'] is True
        hist=perf['portfolio_history']
        return {
            'schema_version':1,'mode':'paper','mobile_read_only':True,
            'order_execution_enabled':False,'live_trading_enabled':False,
            'provider_network_used':False,'profitability_validated':False,
            'push_notification_sent':False,
            'generated_at_utc':self.clock().isoformat(),
            'account_binding_consistent':binding,
            'history_consistent':binding,
            'snapshot':{
                'id':perf['snapshot_id'] if binding else None,
                'captured_at_utc':perf['captured_at_utc'] if binding else None,
                'stale':perf['snapshot_stale'] if binding else None,
                'account':account_view(perf['account_report']) if binding else None,
            },
            'history':history_view(hist) if binding and hist is not None else None,
            'local_fifo':fifo_view(perf['local_fifo']) if binding else None,
            'proposal_page':{'count':len(proposals['proposals']),
                             'has_more':proposals['next_before_id'] is not None,
                             'items':[proposal_view(p) for p in proposals['proposals']]},
            'order_page':{'count':len(orders['items']),'has_more':orders['has_more'],
                          'items':[order_view(o) for o in orders['items']]},
            'risk_policy':policy_view(risk),
        }
