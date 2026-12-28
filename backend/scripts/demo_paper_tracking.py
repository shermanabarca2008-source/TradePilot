"""Demo con SQLite temporal, datos sintéticos y la API de Alpaca sustituida."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from scripts.demo_paper_order import synthetic_fixture,AT
from app.paper_tracking.store import TrackingStore
from app.paper_tracking.service import TrackingService
from app.paper_submission.client import fingerprint

class FakeTrackingRead:
    def __init__(self,broker):
        self.broker=broker
        self.get_count=0
    def account_fingerprint(self):
        self.get_count+=1
        return fingerprint(self.broker.account_raw())
    def order_lookup(self,key):
        self.get_count+=1
        return self.broker.order_lookup(key)

def fixture(path,sell=False,uncertain=False):
    submit,broker,pid,clock=synthetic_fixture(path,sell=sell,uncertain=uncertain)
    entry=submit.submit(pid,lambda draft,phrase:phrase)
    ident=entry['submission']['id']
    reader=FakeTrackingRead(broker)
    store=TrackingStore(path,clock=lambda:int(clock[0].timestamp()))
    service=TrackingService(store=store,client_factory=lambda:reader,clock=lambda:clock[0],
                            guarded=lambda key,action:action(),
                            budget=lambda:{'synthetic_budget':True})
    # El bróker falso de la fase anterior no incluía timestamps; se agregan aquí.
    broker.observed.update(created_at=clock[0].isoformat(),updated_at=clock[0].isoformat(),
                           asset_class='us_equity',replaces=None,replaced_by=None)
    return service,reader,broker,ident,clock

def advance(broker,clock,**values):
    clock[0]+=timedelta(seconds=10)
    broker.observed.update(updated_at=clock[0].isoformat(),**values)

def run_demo():
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/'tracking.sqlite3'
        service,reader,broker,ident,clock=fixture(path,uncertain=True)
        stored=broker.observed
        broker.observed=None
        absent=service.sync(ident)
        broker.observed=stored
        recovered=service.sync(ident)
        advance(broker,clock,status='partially_filled',filled_qty='0.2',filled_avg_price='100')
        partial=service.sync(ident)
        identical=service.sync(ident)
        advance(broker,clock,status='filled',filled_qty=stored['qty'],filled_avg_price='100.05')
        total=service.sync(ident)
        no_pending=service.sync()
        return {'synthetic_data':True,'network_used':False,'actual_orders_sent':0,
                'fake_submission_calls':broker.calls,'fake_get_calls':reader.get_count,
                'not_found_preserved_block':absent['submission']['blocks_new_submissions'],
                'recovery_status':recovered['status'],
                'partial_execution':partial['submission']['metrics'],
                'duplicate_snapshot_status':identical['status'],
                'final_execution':total['submission']['metrics'],
                'final_order_block':total['submission']['blocks_new_submissions'],
                'after_terminal':no_pending['status'],
                'metrics':{k:v for k,v in service.status().items() if k not in ('recent','local_operation_budget')},
                'event_history':service.events(ident)['events']}

if __name__=='__main__':
    print(json.dumps(run_demo(),ensure_ascii=False,indent=2))
