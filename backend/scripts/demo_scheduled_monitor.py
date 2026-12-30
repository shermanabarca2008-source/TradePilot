"""Un planificador idéntico con reloj, evaluación y proveedores ficticios aislados."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from app.shadow.journal import ShadowJournal, flags as shadow_flags
from app.shadow.observation import project
from app.paper_proposals.store import ProposalStore
from app.paper_proposals.model import flags as proposal_flags
from app.scheduled_monitor.store import ScheduleStore, INTERVAL, iso, worker_lock
from app.scheduled_monitor.service import Monitor

AT=int(datetime(2026,12,28,15,tzinfo=timezone.utc).timestamp())

class FakeOps:
    """Ningún acceso a cuentas, red ni directorio data."""
    def __init__(self,path,clock):
        self.clock=clock
        self.journal=ShadowJournal(path,clock=clock)
        self.proposals=ProposalStore(path,clock=clock)
        self.calls=[]
        self.open=True
        self.quota=True
        self.directional=True

    def budget(self):
        self.calls.append('budget_local')
        return self.quota

    def market_clock(self):
        self.calls.append('fake_clock')
        t=self.clock()
        return {'provider':'Alpaca','mode':'paper','read_only':True,
                'order_execution_enabled':False,'live_trading_enabled':False,
                'market':'US equities regular session','is_open':self.open,
                'timestamp':iso(t),'fetched_at':iso(t),'next_open':iso(t+86400),
                'next_close':iso(t+(21600 if self.open else 90000))}

    def scan(self,asset,now):
        self.calls.append('fake_history:'+asset.symbol)
        return {'symbol':asset.symbol,'category':asset.category,'score':3.0 if asset.symbol=='AAPL' else 1.0}

    def evaluate(self,symbol):
        self.calls.append('fake_shadow:'+symbol)
        from app.scheduled_monitor.service import UNIVERSE
        category=next(a.category for a in UNIVERSE if a.symbol==symbol)
        event,fresh=self.journal.reserve(symbol,category,'scheduled_demo',False)
        if fresh:
            raw={'symbol':symbol,'category':category,'mode':'paper','order_execution_enabled':False,
                 'live_trading_enabled':False,'backtest_validated':False,'risk_validated':False,
                 'decision':'LIMITS_PASS_SIMULATION' if self.directional else 'WAIT',
                 'strategy_hypothesis':'BULLISH' if self.directional else 'WAIT',
                 'last_bar_date':'2026-12-24','reasons':['historical_estimate_only'],
                 'illustrative_plan':{'reference_close_usd':'100','notional_cap_usd':'60',
                    'risk_budget_usd':'3','estimated_loss_at_reference_distance_usd':'2.40',
                    'asset_tradability_verified':False,'fractionability_verified':False,
                    'live_price_verified':False,'stop_order_created':False} if self.directional else None}
            decision,payload=project(symbol,category,raw)
            event=self.journal.finish(event['id'],decision,payload)
        return {'recorded_now':fresh,'evaluated_now':fresh,'reused_historical_observation':not fresh,
                'paused_now':False,'event':event,'observation_is_order_authorization':False,**shadow_flags()}

    def propose(self,event_id):
        self.calls.append('local_proposal')
        return {**self.proposals.from_shadow(event_id,False),**proposal_flags()}

def run_demo():
    with TemporaryDirectory(prefix='tradepilot-schedule-demo-') as tmp:
        path=Path(tmp)
        now=[AT]
        paused=[True]
        clock=lambda:now[0]
        ops=FakeOps(path/'shadow.sqlite3',clock)
        store=ScheduleStore(path/'schedule.sqlite3',clock)
        def create():
            return Monitor(ScheduleStore(store.path,clock),ops,lambda:paused[0],lambda:True,lambda:None,True)
        with worker_lock(store.lock_path):
            m=create()
            paused_result=m.tick()
            calls_while_paused=len(ops.calls)
            paused[0]=False
            first=m.tick()
            restarted=create().tick()
            now[0]+=INTERVAL
            ops.open=False
            closed=m.tick()
            final=m.status()
        return {'synthetic_demo':True,'provider_network_used':False,'actual_orders_sent':0,
                'calls_while_paused':calls_while_paused,'paused':paused_result,'first':first,
                'restart':restarted,'closed':closed,'status':final,'synthetic_calls':ops.calls}

if __name__=='__main__':
    print(json.dumps(run_demo(),indent=2,ensure_ascii=False))
