"""Una consulta acotada, sin enviar/cancelar/reemplazar órdenes ni crear propuestas."""
from datetime import datetime,timezone
from pathlib import Path
import re
from app.paper_preflight import routes as preflight
from app.paper_preflight.client import ReadError
from app.paper_submission.model import SubmissionError,require
from .client import TrackingReadClient
from .store import TrackingStore
from .model import flags

def now():
    return datetime.now(timezone.utc)

class TrackingService:
    def __init__(self,store=None,client_factory=TrackingReadClient,clock=now,
                 guarded=None,budget=None):
        self.store=store if store is not None else TrackingStore(
            Path(__file__).resolve().parents[2]/'data'/'shadow_evaluations.sqlite3')
        self.client_factory=client_factory
        self.clock=clock
        self.guarded=guarded if guarded is not None else preflight.guarded
        self.budget=budget if budget is not None else preflight.guard.stats

    def status(self):
        return {'status':'LOCAL_STATUS',**self.store.summary(),
                'local_operation_budget':self.budget(),'scheduler_enabled':False,**flags()}

    def orders(self,limit=20,before_id=None,unresolved_only=False):
        return {**self.store.orders(limit,before_id,unresolved_only),**flags()}

    def detail(self,ident):
        return {'submission':self.store.detail(ident),**flags()}

    def events(self,ident,limit=30,before_id=None):
        return {**self.store.events(ident,limit,before_id),**flags()}

    def sync(self,ident=None):
        """Incluso en pausa/mercado cerrado. No crea reservas ni realiza POST a Alpaca."""
        target=self.store.target(ident)
        if target is None:
            return {'status':'NO_PENDING_SUBMISSIONS','network_used':False,**flags()}
        if not target['blocks_new_submissions']:
            return {'status':'ALREADY_TERMINAL','submission':target,'network_used':False,**flags()}
        ident=target['id']

        def run():
            current=self.store.target(ident)
            if not current['blocks_new_submissions']:
                return {'status':'ALREADY_TERMINAL','submission':current,'network_used':False,**flags()}
            requests=0
            try:
                client=self.client_factory()
                requests+=1
                fingerprint=client.account_fingerprint()
                require(isinstance(fingerprint,str) and re.fullmatch(r'[0-9a-f]{64}',fingerprint),
                        'paper_account_identity_unverified')
                # No consultar una orden de otra cuenta. No exponemos la huella.
                self.store.lookup(ident,fingerprint)
                requests+=1
                raw=client.order_lookup(current['order']['client_order_id'])
            except ReadError as exc:
                return {**self.store.error(ident,exc.reason,exc.status),
                        'network_used':requests>0,'broker_get_attempts':requests,**flags()}
            except SubmissionError as exc:
                return {**self.store.error(ident,exc.reason,conflict=True),
                        'network_used':requests>0,'broker_get_attempts':requests,**flags()}
            result=self.store.record(ident,fingerprint,raw,self.clock())
            return {**result,'network_used':True,'broker_get_attempts':requests,**flags()}
        return self.guarded(('paper_tracking_sync',ident),run)
