"""Persistencia de informes de lectura, separada del diario de ejecución."""
from contextlib import closing
import json
import re
from app.paper_tracking.store import TrackingStore
from app.paper_submission.store import dump
from app.paper_submission.model import require
from app.shadow.journal import iso
from .fifo import fifo_report

SCHEMA="""
CREATE TABLE IF NOT EXISTS paper_performance_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_fingerprint TEXT NOT NULL,
    captured_at INTEGER NOT NULL,
    account_json TEXT NOT NULL,
    history_json TEXT NOT NULL
);
"""

def valid_fingerprint(value):
    return isinstance(value,str) and bool(re.fullmatch(r'[0-9a-f]{64}',value))

class PerformanceStore(TrackingStore):
    def _connect(self):
        db=super()._connect()
        try:
            db.executescript(SCHEMA)
            return db
        except Exception:
            db.close()
            raise

    def _now(self,db):
        ts=super()._now(db)
        maximum=db.execute('SELECT MAX(captured_at) FROM paper_performance_snapshots').fetchone()[0]
        require(maximum is None or maximum<=ts,'performance_clock_regression')
        return ts

    @staticmethod
    def _identities(db,table):
        # Solo nombres internos fijos.
        require(table in ('paper_submissions','paper_performance_snapshots'),'invalid_table')
        return {r[0] for r in db.execute('SELECT DISTINCT account_fingerprint FROM '+table)}

    def _check_identity(self,db,account):
        require(valid_fingerprint(account),'paper_account_identity_unverified')
        bound=self._identities(db,'paper_submissions')|self._identities(db,'paper_performance_snapshots')
        require(not bound or bound=={account},'paper_account_changed')

    def ensure_account(self,account):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            self._check_identity(db,account)

    def save(self,account,projection,history):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            self._check_identity(db,account)
            ts=self._now(db)
            cur=db.execute('INSERT INTO paper_performance_snapshots(account_fingerprint,captured_at,account_json,history_json) VALUES(?,?,?,?)',
                           (account,ts,dump(projection),dump(history)))
            return {'snapshot_id':cur.lastrowid,'captured_at_utc':iso(ts)}

    def _bundle(self,db):
        sub_ids=self._identities(db,'paper_submissions')
        snap_ids=self._identities(db,'paper_performance_snapshots')
        sub_ok=len(sub_ids)<=1 and all(valid_fingerprint(x) for x in sub_ids)
        consistent=sub_ok and len(sub_ids|snap_ids)<=1 and all(valid_fingerprint(x) for x in snap_ids)
        report=None
        if sub_ok:
            rows=db.execute('SELECT * FROM paper_submissions ORDER BY id').fetchall()
            report=fifo_report([self.view(row) for row in rows])
        snapshot=db.execute('SELECT * FROM paper_performance_snapshots ORDER BY id DESC LIMIT 1').fetchone()
        result={'account_binding_consistent':consistent,'local_fifo':report,'account_report':None,
                'portfolio_history':None,'snapshot_id':None,'captured_at_utc':None,
                'snapshot_age_seconds':None,'snapshot_stale':None}
        if snapshot is not None and consistent:
            age=int(self.clock())-snapshot['captured_at']
            require(age>=0,'performance_clock_regression')
            result.update(account_report=json.loads(snapshot['account_json']),
                portfolio_history=json.loads(snapshot['history_json']),snapshot_id=snapshot['id'],
                captured_at_utc=iso(snapshot['captured_at']),snapshot_age_seconds=age,snapshot_stale=age>900)
        return result

    def performance_summary(self):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            result=self._bundle(db)
            if result['local_fifo'] is not None:
                sales=result['local_fifo'].pop('sales')
                result['local_fifo']['sale_count']=len(sales)
                result['local_fifo']['recent_sales']=list(reversed(sales[-10:]))
            if result['portfolio_history'] is not None:
                result['portfolio_history'].pop('points')
            return result

    def performance_history(self):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            # La identidad se vuelve a comprobar en la misma transacción.
            bundle=self._bundle(db)
            history=bundle['portfolio_history']
            return {'account_binding_consistent':bundle['account_binding_consistent'],
                    'snapshot_id':bundle['snapshot_id'],'captured_at_utc':bundle['captured_at_utc'],
                    'snapshot_stale':bundle['snapshot_stale'],
                    **(history if history is not None else {'status':'NO_SNAPSHOT','points':[]})}

    def performance_trades(self,limit=20,before_id=None):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            bundle=self._bundle(db)
            report=bundle['local_fifo']
            sales=list(reversed(report['sales'])) if report is not None else []
            if before_id is not None:
                sales=[r for r in sales if r['sell_submission_id']<before_id]
            items=sales[:limit]
            return {'account_binding_consistent':bundle['account_binding_consistent'],
                    'status':report['status'] if report is not None else 'ACCOUNT_BINDING_CONFLICT',
                    'count':len(items),'trades':items,
                    'next_before_id':items[-1]['sell_submission_id'] if len(sales)>limit else None,
                    'net_realized_pnl_usd':None}
