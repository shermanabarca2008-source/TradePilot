"""Historial adicional en el mismo SQLite. Actualiza reserva y evento atómicamente."""
from contextlib import closing
import json
import re
from app.paper_submission.store import SubmissionStore,dump
from app.paper_submission.model import SubmissionError,require
from app.shadow.journal import iso
from .model import validate_observation,progress,order_metrics,aggregate,comparable

SCHEMA="""
CREATE TABLE IF NOT EXISTS paper_tracking_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id INTEGER NOT NULL REFERENCES paper_submissions(id),
    checked_at INTEGER NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('OBSERVED','UNCHANGED','NOT_FOUND','READ_ERROR','CONFLICT')),
    reason TEXT NOT NULL,
    observation_json TEXT,
    http_status INTEGER
);
CREATE INDEX IF NOT EXISTS paper_tracking_submission_id ON paper_tracking_events(submission_id,id);
"""

class TrackingStore(SubmissionStore):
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
        maximum=db.execute('SELECT MAX(checked_at) FROM paper_tracking_events').fetchone()[0]
        require(maximum is None or maximum<=ts,'tracking_clock_regression')
        return ts

    @staticmethod
    def _event_view(row):
        if row is None:
            return None
        return {'id':row['id'],'submission_id':row['submission_id'],
                'checked_at_utc':iso(row['checked_at']),'outcome':row['outcome'],
                'reason':row['reason'],'observation':json.loads(row['observation_json']) if row['observation_json'] else None,
                'provider_http_status':row['http_status']}

    def _latest_tracking(self,db,ident,observed_only=False):
        condition=" AND outcome IN ('OBSERVED','UNCHANGED')" if observed_only else ''
        return self._event_view(db.execute(
            'SELECT * FROM paper_tracking_events WHERE submission_id=?'+condition+' ORDER BY id DESC LIMIT 1',
            (ident,)).fetchone())

    def _view_tracking(self,db,row):
        base=self.view(row)
        metrics=order_metrics(base)
        latest=self._latest_tracking(db,row['id'])
        return {**base,'metrics':metrics,'last_tracking_event':latest,
                'attention_required':base['state'] in ('SUBMITTING','UNKNOWN')
                    or metrics['lifecycle']=='MANUAL_REVIEW'
                    or bool(latest and latest['outcome'] in ('NOT_FOUND','READ_ERROR','CONFLICT'))}

    def summary(self):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            rows=db.execute('SELECT * FROM paper_submissions ORDER BY id DESC').fetchall()
            views=[self.view(r) for r in rows]
            totals=aggregate(views)
            events=db.execute('SELECT COUNT(*),MAX(checked_at) FROM paper_tracking_events').fetchone()
            return {**totals,'tracking_event_count':events[0],
                    'last_checked_at_utc':iso(events[1]) if events[1] is not None else None,
                    'recent':[self._view_tracking(db,r) for r in rows[:10]]}

    def orders(self,limit=20,before_id=None,unresolved_only=False):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            cond=' WHERE id < ?' if before_id is not None else ''
            params=(before_id,) if before_id is not None else ()
            rows=db.execute('SELECT * FROM paper_submissions'+cond+' ORDER BY id DESC',params).fetchall()
            if unresolved_only:
                rows=[r for r in rows if self.unresolved(r)]
            items=[self._view_tracking(db,r) for r in rows[:limit]]
            return {'count':len(items),'orders':items,
                    'next_before_id':items[-1]['id'] if len(rows)>limit else None}

    def detail(self,ident):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            return self._view_tracking(db,self._row(db,ident))

    def events(self,ident,limit=30,before_id=None):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            self._row(db,ident)
            cond=' AND id < ?' if before_id is not None else ''
            params=(ident,before_id,limit+1) if before_id is not None else (ident,limit+1)
            rows=db.execute('SELECT * FROM paper_tracking_events WHERE submission_id=?'+cond+
                            ' ORDER BY id DESC LIMIT ?',params).fetchall()
            items=[self._event_view(r) for r in rows[:limit]]
            return {'submission_id':ident,'count':len(items),'events':items,
                    'next_before_id':items[-1]['id'] if len(rows)>limit else None}

    def target(self,ident=None):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            if ident is not None:
                return self._view_tracking(db,self._row(db,ident))
            for row in db.execute('SELECT * FROM paper_submissions ORDER BY id'):
                if self.unresolved(row):
                    return self._view_tracking(db,row)
            return None

    def _record(self,db,row,now,outcome,reason,obs=None,http_status=None):
        require(isinstance(reason,str) and re.fullmatch(r'[a-z0-9_]{1,100}',reason),'tracking_reason_invalid')
        if http_status is not None:
            require(type(http_status) is int and 100<=http_status<=599,'tracking_http_status_invalid')
        cur=db.execute("""INSERT INTO paper_tracking_events
             (submission_id,checked_at,outcome,reason,observation_json,http_status) VALUES(?,?,?,?,?,?)""",
             (row['id'],now,outcome,reason,dump(obs) if obs else None,http_status))
        event=self._event_view(db.execute('SELECT * FROM paper_tracking_events WHERE id=?',(cur.lastrowid,)).fetchone())
        return {'status':outcome,'event':event,'submission':self._view_tracking(db,self._row(db,row['id']))}

    def error(self,ident,reason,http_status=None,conflict=False):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            row=self._row(db,ident)
            if not self.unresolved(row):
                return {'status':'ALREADY_TERMINAL','submission':self._view_tracking(db,row)}
            return self._record(db,row,now,'CONFLICT' if conflict else 'READ_ERROR',reason,http_status=http_status)

    def record(self,ident,account,raw,received_at):
        """Commit conjunto: nunca desbloquea por 404, conflicto o un dato incompleto."""
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            row=self._row(db,ident)
            if not self.unresolved(row):
                return {'status':'ALREADY_TERMINAL','submission':self._view_tracking(db,row)}
            if row['account_fingerprint']!=account:
                return self._record(db,row,now,'CONFLICT','paper_account_changed')
            if raw is None:
                return self._record(db,row,now,'NOT_FOUND','order_not_found_at_query',http_status=404)
            old=self._observe(row)
            last=self._latest_tracking(db,ident,True)
            try:
                obs=validate_observation(raw,json.loads(row['order_json']),iso(row['approved_at']),received_at)
                progress(old,obs,last['observation'] if last else None)
            except SubmissionError as exc:
                return self._record(db,row,now,'CONFLICT',exc.reason)
            # La primera observación añade metadatos incluso si el estado era igual.
            same=bool(last and old and comparable(old)==comparable(obs)
                      and comparable(last['observation'])==comparable(obs)
                      and last['observation']['broker_updated_at_utc']==obs['broker_updated_at_utc'])
            if same:
                return self._record(db,row,now,'UNCHANGED','broker_snapshot_unchanged',obs)
            db.execute('UPDATE paper_submissions SET state=?,updated_at=?,reason=?,observation_json=? WHERE id=?',
                       ('OBSERVED',now,'tracking_broker_observed',dump(obs),ident))
            self._audit_event(db,ident,now,'OBSERVED','tracking_broker_observed')
            return self._record(db,row,now,'OBSERVED','broker_snapshot_verified',obs)
