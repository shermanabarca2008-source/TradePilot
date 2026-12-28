"""Informe de solo lectura y actualización explícita, con presupuesto compartido."""
from datetime import datetime,timezone
from pathlib import Path
from app.paper_preflight import routes as preflight
from app.paper_preflight.client import ReadError
from app.paper_submission.model import SubmissionError
from .client import PerformanceReadClient
from .history import account_projection,project_history
from .store import PerformanceStore

def now():
    return datetime.now(timezone.utc)

def flags():
    return {'mode':'paper','broker_read_only':True,'order_execution_enabled':False,
            'live_trading_enabled':False,'profitability_validated':False,
            'push_notification_sent':False,'scheduler_enabled':False,
            'purpose':'descriptive_performance_only'}

class PerformanceService:
    def __init__(self,store=None,client_factory=PerformanceReadClient,clock=now,guarded=None,budget=None):
        self.store=store if store is not None else PerformanceStore(
            Path(__file__).resolve().parents[2]/'data'/'shadow_evaluations.sqlite3')
        self.client_factory=client_factory
        self.clock=clock
        self.guarded=guarded if guarded is not None else preflight.guarded
        self.budget=budget if budget is not None else preflight.guard.stats

    def status(self):
        return {'status':'LOCAL_STATUS',**self.store.performance_summary(),
                'local_operation_budget':self.budget(),**flags()}

    def history(self):
        return {**self.store.performance_history(),**flags()}

    def trades(self,limit=20,before_id=None):
        return {**self.store.performance_trades(limit,before_id),**flags()}

    def refresh(self):
        def run():
            requests=0
            try:
                client=self.client_factory()
                requests+=1
                account,projection=account_projection(client.account_raw())
                self.store.ensure_account(account)
                requests+=1
                history=project_history(client.portfolio_history(),self.clock())
                snapshot=self.store.save(account,projection,history)
            except ReadError as exc:
                return {'status':'BLOCKED','reason':exc.reason,'provider_http_status':exc.status,
                        'previous_snapshot_unchanged':True,'broker_get_attempts':requests,**flags()}
            except SubmissionError as exc:
                return {'status':'BLOCKED','reason':exc.reason,
                        'previous_snapshot_unchanged':True,'broker_get_attempts':requests,**flags()}
            return {'status':'SNAPSHOT_SAVED',**snapshot,'broker_get_attempts':requests,
                    'history_point_count':history['point_count'],**flags()}
        return self.guarded(('paper_performance_refresh',),run)
