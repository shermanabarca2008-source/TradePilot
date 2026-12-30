"""Agenda persistente Linux. Reserva antes de red, nunca recupera ciclos perdidos."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
import fcntl
import json
import os
import sqlite3
import time

DATA=Path(__file__).resolve().parents[2]/'data'
INTERVAL=30*60
DAILY_LIMIT=12
BATCH=3
STATES=('RUNNING','INTERRUPTED','PAUSED','QUOTA_BLOCKED','MARKET_CLOSED',
        'NO_CANDIDATE','NO_PROPOSAL','PROPOSAL_CREATED','PROPOSAL_ALREADY_EXISTS',
        'PROPOSAL_REJECTED','SHADOW_BUSY','ERROR')
SCHEMA="""
CREATE TABLE IF NOT EXISTS scheduled_cycles(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    next_due_at INTEGER NOT NULL,
    cursor_before INTEGER NOT NULL CHECK(cursor_before>=0),
    cursor_after INTEGER NOT NULL CHECK(cursor_after>=0),
    state TEXT NOT NULL CHECK(state IN ('RUNNING','INTERRUPTED','PAUSED','QUOTA_BLOCKED',
       'MARKET_CLOSED','NO_CANDIDATE','NO_PROPOSAL','PROPOSAL_CREATED','PROPOSAL_ALREADY_EXISTS',
       'PROPOSAL_REJECTED','SHADOW_BUSY','ERROR')),
    batch_json TEXT NOT NULL,
    result_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS scheduled_started ON scheduled_cycles(started_at);
"""

class ScheduleError(Exception):
    pass

def require(condition,reason):
    if not condition:
        raise ScheduleError(reason)

def iso(ts):
    return None if ts is None else datetime.fromtimestamp(ts,timezone.utc).isoformat()

def view(row):
    if row is None:
        return None
    return {'cycle_id':row['id'],'state':row['state'],
            'started_at_utc':iso(row['started_at']),'finished_at_utc':iso(row['finished_at']),
            'next_due_at_utc':iso(row['next_due_at']),'cursor_before':row['cursor_before'],
            'cursor_after':row['cursor_after'],'batch':json.loads(row['batch_json']),
            'result':json.loads(row['result_json'])}

@contextmanager
def worker_lock(path):
    """Bloqueo de proceso local, se libera incluso al morir el proceso. No borrar el archivo."""
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ScheduleError('monitor_already_running') from None
        yield
    finally:
        os.close(fd)

class ScheduleStore:
    def __init__(self,path=None,clock=time.time):
        self.path=Path(path if path is not None else DATA/'scheduled_monitor.sqlite3')
        self.clock=clock

    @property
    def lock_path(self):
        return self.path.with_suffix('.db-lock')

    def _connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=5)
        try:
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA synchronous=FULL')
            db.executescript(SCHEMA)
            return db
        except Exception:
            db.close()
            raise

    def _now(self,db):
        now=int(self.clock())
        stamp=db.execute('SELECT MAX(started_at),MAX(finished_at) FROM scheduled_cycles').fetchone()
        require(all(t is None or t<=now for t in stamp),'scheduler_clock_regression')
        return now

    @staticmethod
    def _last(db):
        return db.execute('SELECT * FROM scheduled_cycles ORDER BY id DESC LIMIT 1').fetchone()

    @staticmethod
    def _used(db,now):
        day=now//86400*86400
        return db.execute('SELECT COUNT(*) FROM scheduled_cycles WHERE started_at>=? AND started_at<?',
                          (day,day+86400)).fetchone()[0]

    def recover(self):
        """Llamar exclusivamente con el flock del trabajador adquirido."""
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            row=self._last(db)
            if row is not None and row['state']=='RUNNING':
                db.execute("""UPDATE scheduled_cycles SET state='INTERRUPTED',finished_at=?,
                    next_due_at=MAX(next_due_at,?),result_json=? WHERE id=?""",
                           (now,now+INTERVAL,json.dumps({'reason':'previous_cycle_interrupted_no_retry'}),row['id']))

    def status(self):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN')
            now=self._now(db)
            last=self._last(db)
            used=self._used(db,now)
            due=last['next_due_at'] if last is not None else now
            if used>=DAILY_LIMIT:
                due=max(due,(now//86400+1)*86400)
            return {'utc_day':iso(now)[:10],'daily_attempts':used,'daily_limit':DAILY_LIMIT,
                    'daily_remaining':max(0,DAILY_LIMIT-used),'interval_seconds':INTERVAL,
                    'batch_size':BATCH,'next_eligible_at_utc':iso(due),'due_now':now>=due,
                    'cursor':last['cursor_after'] if last is not None else 0,'last_cycle':view(last)}

    def reserve(self):
        """Reserva persistente antes de cualquier llamada a un proveedor."""
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            last=self._last(db)
            require(last is None or last['state']!='RUNNING','cycle_in_progress')
            if self._used(db,now)>=DAILY_LIMIT or (last is not None and now<last['next_due_at']):
                return None
            cursor=0 if last is None else last['cursor_after']
            cur=db.execute("""INSERT INTO scheduled_cycles
                (started_at,next_due_at,cursor_before,cursor_after,state,batch_json,result_json)
                VALUES(?,?,?,?,'RUNNING','[]','{}')""",(now,now+INTERVAL,cursor,cursor))
            return {'id':cur.lastrowid,'cursor':cursor}

    def set_batch(self,ident,symbols,next_cursor):
        require(type(next_cursor) is int and next_cursor>=0 and len(symbols)==BATCH
                and len(set(symbols))==BATCH,'invalid_scheduler_batch')
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            self._now(db)
            row=self._last(db)
            require(row is not None and row['id']==ident and row['state']=='RUNNING'
                    and row['batch_json']=='[]','cycle_not_available')
            db.execute('UPDATE scheduled_cycles SET cursor_after=?,batch_json=? WHERE id=?',
                       (next_cursor,json.dumps(symbols,separators=(',',':')),ident))

    def finish(self,ident,state,result,not_before=None):
        require(state in STATES and state!='RUNNING','invalid_cycle_state')
        payload=json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(',',':'))
        require(len(payload)<=8192,'cycle_result_too_large')
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            row=self._last(db)
            require(row is not None and row['id']==ident and row['state']=='RUNNING','cycle_not_available')
            due=max(row['next_due_at'],now+INTERVAL,not_before or 0)
            db.execute("""UPDATE scheduled_cycles SET state=?,finished_at=?,next_due_at=?,result_json=?
                       WHERE id=?""",(state,now,due,payload,ident))
            return view(self._last(db))
