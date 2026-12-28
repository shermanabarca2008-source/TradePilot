"""Demostración aislada sin credenciales, sin red ni acceso a la BD real."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from app.paper_performance.fifo import fifo_report
from app.paper_performance.history import project_history
from app.paper_performance.service import PerformanceService
from app.paper_performance.store import PerformanceStore

AT=datetime(2026,12,28,21,0,tzinfo=timezone.utc)

def example_order(i,side='buy',qty='0.5',price='100',symbol='AAPL',
                  broker_status='filled',filled_qty=None,avg=None):
    return {'id':i,'state':'OBSERVED','blocks_new_submissions':False,
        'order':{'symbol':symbol,'qty':qty,'side':side,'type':'limit','time_in_force':'day',
                 'limit_price':price,'extended_hours':False,'client_order_id':f'tp-p-{i:040x}'},
        'observation':{'terminal':True,'broker_status':broker_status,'broker_order_id':f'synthetic-{i}',
                       'filled_qty':qty if filled_qty is None else filled_qty,
                       'filled_avg_price':price if avg is None else avg}}

def example_orders():
    return [example_order(1),example_order(2,qty='0.25',price='110'),
            example_order(3,'sell','0.6','120')]

def example_account():
    return {'id':'c7ba2397-3422-4e5e-90bc-315d135002d7','currency':'USD','status':'ACTIVE',
            'cash':'280','equity':'315','last_equity':'302','long_market_value':'35',
            'short_market_value':'0','buying_power':'280'}

def example_history():
    return {'timeframe':'1D','base_value':300,'base_value_asof':'2026-12-25',
            'timestamp':[int((AT-timedelta(days=3-i)).timestamp()) for i in range(4)],
            'equity':[300,310,302,315],'profit_loss':[0,0,-8,5],
            'profit_loss_pct':[0,0,-0.0258064516,0.0161290323],
            'cashflow':{'CSD':[0,10,0,0]}}

class FakeClient:
    def account_raw(self):
        return example_account()
    def portfolio_history(self):
        return example_history()

def run_demo():
    with TemporaryDirectory() as root:
        store=PerformanceStore(Path(root)/'demo.sqlite3',clock=lambda:AT.timestamp())
        svc=PerformanceService(store=store,client_factory=FakeClient,clock=lambda:AT,
                               guarded=lambda key,action:action(),budget=lambda:{'demo':True})
        refresh=svc.refresh()
        account=svc.status()
        return {'synthetic_demo_only':True,'real_network_used':False,
                'real_database_used':False,'fictional_local_fifo':fifo_report(example_orders()),
                'fictional_account_report':account['account_report'],
                'fictional_portfolio_history':svc.history(),
                'temporary_snapshot':refresh}

if __name__=='__main__':
    print(json.dumps(run_demo(),indent=2,ensure_ascii=False))
