"""Proyección acotada del último estado de cada registro, sin red ni escritura operativa."""
from contextlib import closing
from datetime import datetime,timezone
from hashlib import sha256
from pathlib import Path
import json
import re
from app.paper_performance.store import PerformanceStore,valid_fingerprint
from app.paper_submission.model import validate_payload,require
from app.paper_proposals.model import ASSETS,STATES
from app.risk.policy import pause,number,fmt
from app.shadow.journal import iso

PAGE=20
ORDER_NOTICE_SECONDS=600

PROPOSAL_LABELS={
    'PENDING_REVIEW':'Propuesta pendiente de revisión',
    'ACKNOWLEDGED':'Propuesta revisada',
    'DISMISSED':'Propuesta descartada',
    'EXPIRED':'Propuesta vencida',
    'CANCELED_PAUSE':'Propuesta cancelada por pausa',
    'SUPERSEDED':'Propuesta reemplazada',
}
ORDER_LABELS={
    'COMPLETE':'Orden ejecutada según última observación',
    'PARTIAL_TERMINAL':'Orden parcial y finalizada',
    'TERMINAL_NO_FILL':'Orden finalizada sin ejecución',
    'PARTIAL_OPEN':'Orden parcialmente ejecutada, aún abierta',
    'OPEN':'Orden observada, aún abierta',
    'MANUAL_REVIEW':'Orden requiere revisión',
    'PENDING_RECONCILIATION':'Reserva local o envío por conciliar; no confirma ejecución',
    'ABORTED_BEFORE_SEND':'Orden abortada antes del envío',
}
ATTENTION={'READ_ERROR','NOT_FOUND','CONFLICT'}

def now():
    return datetime.now(timezone.utc)

def event_key(*parts):
    return sha256(json.dumps(parts,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()

def canonical_qty(value):
    return None if value is None else fmt(number(value).normalize())

def proposal_notice(row,latest,paused,ts):
    require(row['symbol'] in ASSETS and row['state'] in STATES
            and row['direction'] in ('ENTRY_REVIEW','EXIT_REVIEW'),'invalid_proposal_notice')
    require(row['created_at']<=row['updated_at']<=ts and row['expires_at']>=row['created_at'],
            'notice_clock_invalid')
    state=row['state']
    # Calcular estado efectivo para no anunciar una propuesta obsoleta.
    # No mutar el diario ni ejecutar una revisión.
    if state in ('PENDING_REVIEW','ACKNOWLEDGED'):
        if paused:
            state='CANCELED_PAUSE'
        elif ts>=row['expires_at']:
            state='EXPIRED'
        elif latest!=row['source_event_id']:
            state='SUPERSEDED'
    direction='Entrada' if row['direction']=='ENTRY_REVIEW' else 'Salida'
    eligible=state=='PENDING_REVIEW' and ts<row['expires_at'] and not paused
    return {'key':event_key('proposal',row['id'],row['created_at'],row['symbol'],state),
            'kind':'proposal','subject_id':row['id'],'symbol':row['symbol'],
            'state':state,'direction':row['direction'],'title':PROPOSAL_LABELS[state],
            'message':f"{row['symbol']} · {direction} experimental. No es una orden.",
            'observed_at_utc':iso(row['updated_at']),
            'expires_at_utc':iso(row['expires_at']),
            'notify_eligible':eligible,'authorization':False}

def order_notice(row,ts):
    order=validate_payload(row['order'])
    m=row['metrics']
    lifecycle=m['lifecycle']
    require(lifecycle in ORDER_LABELS,'invalid_order_notice')
    last=row['last_tracking_event']
    outcome=last['outcome'] if last else None
    warn=outcome in ATTENTION and row['blocks_new_submissions']
    changed=datetime.fromisoformat(row['updated_at_utc'])
    if warn:
        changed=max(changed,datetime.fromisoformat(last['checked_at_utc']))
    require(changed.tzinfo is not None and changed.timestamp()<=ts,'notice_clock_invalid')
    # Cambios de precio medio, reloj o polling sin variación semántica no disparan un aviso.
    key=event_key('order',row['id'],row['approved_at_utc'],order['symbol'],
                  row['state'],lifecycle,m['broker_status'],canonical_qty(m['filled_qty']),
                  outcome if warn else None)
    side='Compra' if order['side']=='buy' else 'Venta'
    title='Seguimiento incierto; revisar conciliación' if warn else ORDER_LABELS[lifecycle]
    return {'key':key,'kind':'order','subject_id':row['id'],'symbol':order['symbol'],
            'state':lifecycle,'direction':order['side'],'title':title,
            'message':f"{order['symbol']} · {side} Paper. Estado del diario; no es autorización.",
            'observed_at_utc':changed.isoformat(),'expires_at_utc':None,
            'notify_eligible':ts-changed.timestamp()<=ORDER_NOTICE_SECONDS,
            'authorization':False}

class NoticeStore(PerformanceStore):
    def snapshot(self,paused):
        require(type(paused) is bool,'invalid_pause')
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            ts=self._now(db)
            identities=self._identities(db,'paper_submissions')|self._identities(db,'paper_performance_snapshots')
            binding=len(identities)<=1 and all(valid_fingerprint(v) for v in identities)
            props=db.execute('SELECT * FROM paper_proposals ORDER BY id DESC LIMIT ?', (PAGE+1,)).fetchall()
            submissions=db.execute('SELECT * FROM paper_submissions ORDER BY id DESC LIMIT ?', (PAGE+1,)).fetchall()
            items=[proposal_notice(p,self._latest(db,p['symbol']),paused,ts) for p in props[:PAGE]]
            if not binding:
                for item in items:
                    item['notify_eligible']=False
            if binding:
                items.extend(order_notice(self._view_tracking(db,row),ts) for row in submissions[:PAGE])
            items.sort(key=lambda item:(datetime.fromisoformat(item['observed_at_utc']),item['key']),reverse=True)
            return {'schema_version':1,'mode':'paper','mobile_read_only':True,
                    'provider_network_used':False,'order_execution_enabled':False,'live_trading_enabled':False,
                    'push_notification_sent':False,'delivery_guaranteed':False,
                    'scope':'latest_local_states_not_event_stream',
                    'generated_at_utc':iso(ts),'account_binding_consistent':binding,
                    'paused':paused,'count':len(items),'items':items,
                    'has_more_proposals':len(props)>PAGE,
                    'has_more_orders':binding and len(submissions)>PAGE}

class NoticeService:
    def __init__(self,path=None,clock=now,pause_fn=pause):
        self.path=Path(path) if path is not None else Path(__file__).resolve().parents[2]/'data'/'shadow_evaluations.sqlite3'
        self.store=NoticeStore(self.path,clock=lambda:clock().timestamp())
        self.pause_fn=pause_fn

    def status(self):
        return self.store.snapshot(self.pause_fn())
