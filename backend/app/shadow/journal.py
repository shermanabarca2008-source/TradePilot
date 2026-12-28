"""Diario SQLite con reserva persistente, cuotas y deduplicación."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
import time

DAILY_LIMIT = 24
SYMBOL_COOLDOWN = 15*60
GLOBAL_COOLDOWN = 60
LEASE_SECONDS = 180
SCHEMA = """
CREATE TABLE IF NOT EXISTS shadow_evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    category TEXT NOT NULL,
    selection TEXT NOT NULL,
    paused_at_start INTEGER NOT NULL,
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    state TEXT NOT NULL CHECK(state IN ('RUNNING','RECORDED','FAILED','ABANDONED')),
    decision TEXT,
    payload TEXT
);
CREATE INDEX IF NOT EXISTS shadow_started ON shadow_evaluations(started_at);
CREATE INDEX IF NOT EXISTS shadow_symbol_started ON shadow_evaluations(symbol,started_at);
"""


class JournalError(Exception):
    def __init__(self, reason, status=503):
        super().__init__(reason)
        self.reason, self.status = reason,status


def iso(seconds):
    return datetime.fromtimestamp(seconds,timezone.utc).isoformat() if seconds is not None else None


def flags():
    return {'mode':'paper','observation_mode':'shadow','submitted_to_broker':False,
            'order_execution_enabled':False,'live_trading_enabled':False,
            'backtest_validated':False,'risk_validated':False}


def read_row(row):
    item = dict(row)
    return {k:item[k] for k in ('id','symbol','category','selection','state','decision')} | {
        'paused_at_start':bool(item['paused_at_start']),
        'started_at_utc':iso(item['started_at']),'finished_at_utc':iso(item['finished_at']),
        'observation':json.loads(item['payload']) if item['payload'] else None,
        **flags()}


class ShadowJournal:
    def __init__(self,path,clock=time.time):
        self.path = Path(path)
        self.clock = clock

    def _connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=5)
        try:
            db.row_factory=sqlite3.Row
            db.executescript(SCHEMA)
            return db
        except Exception:
            db.close()
            raise

    def _now(self,db):
        now = int(self.clock())
        newest = db.execute('SELECT MAX(started_at) FROM shadow_evaluations').fetchone()[0]
        completed = db.execute('SELECT MAX(finished_at) FROM shadow_evaluations').fetchone()[0]
        if any(t is not None and t > now for t in (newest,completed)):
            raise JournalError('local_clock_regression')
        return now

    def _abandon(self,db,now):
        payload=json.dumps({'reason_codes':['evaluation_lease_expired'],'shadow_action':'NO_ACTION'})
        db.execute("""UPDATE shadow_evaluations SET state='ABANDONED',finished_at=?,
                      decision='BLOCKED',payload=? WHERE state='RUNNING' AND started_at<=?""",
                   (now,payload,now-LEASE_SECONDS))

    @staticmethod
    def _row(db,evaluation_id):
        return read_row(db.execute('SELECT * FROM shadow_evaluations WHERE id=?',(evaluation_id,)).fetchone())

    def reserve(self,symbol,category,selection,paused):
        """Una reserva por proceso global y cooldown persistente; no hay red en transacción."""
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            self._abandon(db,now)
            recent=db.execute("""SELECT * FROM shadow_evaluations
                WHERE symbol=? AND started_at>? AND paused_at_start=?
                ORDER BY started_at DESC,id DESC LIMIT 1""",
                (symbol,now-SYMBOL_COOLDOWN,int(paused))).fetchone()
            if recent is not None:
                if recent['state']=='RUNNING':
                    raise JournalError('evaluation_in_progress',409)
                return read_row(recent),False
            if db.execute("SELECT 1 FROM shadow_evaluations WHERE state='RUNNING' LIMIT 1").fetchone():
                raise JournalError('evaluation_in_progress',409)
            start_day=now//86400*86400
            used=db.execute('SELECT COUNT(*) FROM shadow_evaluations WHERE started_at>=? AND started_at<?',
                            (start_day,start_day+86400)).fetchone()[0]
            if used>=DAILY_LIMIT:
                raise JournalError('shadow_daily_limit',429)
            latest=db.execute('SELECT MAX(started_at) FROM shadow_evaluations').fetchone()[0]
            if latest is not None and now-latest<GLOBAL_COOLDOWN:
                raise JournalError('shadow_global_cooldown',429)
            cursor=db.execute("""INSERT INTO shadow_evaluations
                (symbol,category,selection,paused_at_start,started_at,state)
                VALUES (?,?,?,?,?,'RUNNING')""",(symbol,category,selection,int(paused),now))
            return self._row(db,cursor.lastrowid),True

    def finish(self,evaluation_id,decision,payload,failed=False):
        """Solo el evaluador reservado puede finalizar mientras sigue vigente."""
        encoded=json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',',':'))
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            self._abandon(db,now)
            db.execute("""UPDATE shadow_evaluations SET state=?,finished_at=?,decision=?,payload=?
                WHERE id=? AND state='RUNNING' AND started_at>?""",
                ('FAILED' if failed else 'RECORDED',now,decision,encoded,evaluation_id,now-LEASE_SECONDS))
            return self._row(db,evaluation_id)

    def events(self,limit=20,symbol=None,before_id=None):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            self._abandon(db,now)
            filters,params=[],[]
            if symbol is not None:
                filters.append('symbol=?')
                params.append(symbol)
            if before_id is not None:
                filters.append('id<?')
                params.append(before_id)
            where=' WHERE '+' AND '.join(filters) if filters else ''
            rows=db.execute('SELECT * FROM shadow_evaluations'+where+' ORDER BY id DESC LIMIT ?',
                            (*params,limit+1)).fetchall()
            items=[read_row(r) for r in rows[:limit]]
            return {'count':len(items),'events':items,
                    'next_before_id':items[-1]['id'] if len(rows)>limit else None}

    def stats(self):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            self._abandon(db,now)
            start=now//86400*86400
            rows=db.execute('''SELECT state,decision,COUNT(*) AS n FROM shadow_evaluations
                            WHERE started_at>=? AND started_at<? GROUP BY state,decision''',
                            (start,start+86400)).fetchall()
            states,decisions={},{}
            for row in rows:
                states[row['state']]=states.get(row['state'],0)+row['n']
                if row['decision'] is not None:
                    decisions[row['decision']]=decisions.get(row['decision'],0)+row['n']
            used=sum(states.values())
            total=db.execute('SELECT COUNT(*) FROM shadow_evaluations').fetchone()[0]
            return {'utc_day':iso(start)[:10],'daily_used':used,'daily_limit':DAILY_LIMIT,
                    'daily_remaining':DAILY_LIMIT-used,'symbol_cooldown_seconds':SYMBOL_COOLDOWN,
                    'global_cooldown_seconds':GLOBAL_COOLDOWN,'reservation_timeout_seconds':LEASE_SECONDS,
                    'states_today':states,'decisions_today':decisions,'total_observations':total}
