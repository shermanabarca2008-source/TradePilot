"""Estado local transaccional compartido con el diario de Shadow.

No usa red. Una clave única por símbolo y vela previene propuestas duplicadas
(opuestas también); una propuesta terminal jamás se reactiva.
"""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import time
from app.shadow.journal import SCHEMA as SHADOW_SCHEMA, iso
from .model import (ProposalError, source_data, notification, flags, ACTIVE,
                    SOURCE_MAX_AGE, REVIEW_WINDOW)

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_event_id INTEGER NOT NULL UNIQUE REFERENCES shadow_evaluations(id),
    symbol TEXT NOT NULL,
    category TEXT NOT NULL,
    bar_date TEXT NOT NULL,
    direction TEXT NOT NULL CHECK(direction IN ('ENTRY_REVIEW','EXIT_REVIEW')),
    dedup_key TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL CHECK(state IN ('PENDING_REVIEW','ACKNOWLEDGED','DISMISSED','EXPIRED','CANCELED_PAUSE','SUPERSEDED')),
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    source_finished_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    evidence TEXT NOT NULL,
    UNIQUE(symbol,bar_date)
);
CREATE INDEX IF NOT EXISTS proposal_state ON paper_proposals(state,id);
CREATE TABLE IF NOT EXISTS paper_proposal_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id INTEGER NOT NULL REFERENCES paper_proposals(id),
    changed_at INTEGER NOT NULL,
    old_state TEXT,
    new_state TEXT NOT NULL,
    reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS proposal_audit_by_id ON paper_proposal_audit(proposal_id,id);
"""


class ProposalStore:
    def __init__(self,path,clock=time.time):
        self.path=Path(path)
        self.clock=clock

    def _connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=5)
        try:
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.executescript(SHADOW_SCHEMA+SCHEMA)
            return db
        except Exception:
            db.close()
            raise

    def _now(self,db):
        now=int(self.clock())
        shadow=db.execute('SELECT MAX(started_at),MAX(finished_at) FROM shadow_evaluations').fetchone()
        proposals=db.execute('SELECT MAX(updated_at) FROM paper_proposals').fetchone()
        if any(value is not None and value>now for value in (*shadow,*proposals)):
            raise ProposalError('local_clock_regression',503)
        return now

    @staticmethod
    def _latest(db,symbol):
        row=db.execute('SELECT MAX(id) FROM shadow_evaluations WHERE symbol=?',(symbol,)).fetchone()
        return row[0]

    @staticmethod
    def _get(db,proposal_id):
        row=db.execute('SELECT * FROM paper_proposals WHERE id=?',(proposal_id,)).fetchone()
        if row is None:
            raise ProposalError('proposal_not_found',404)
        return row

    @staticmethod
    def _audit(db,id_,now,old,new,reason):
        db.execute('''INSERT INTO paper_proposal_audit
            (proposal_id,changed_at,old_state,new_state,reason) VALUES(?,?,?,?,?)''',
            (id_,now,old,new,reason))

    def _transition(self,db,row,now,new,reason):
        db.execute('UPDATE paper_proposals SET state=?,updated_at=? WHERE id=?',
                   (new,now,row['id']))
        self._audit(db,row['id'],now,row['state'],new,reason)

    def _sweep(self,db,now,paused):
        rows=db.execute("SELECT * FROM paper_proposals WHERE state IN ('PENDING_REVIEW','ACKNOWLEDGED')").fetchall()
        for row in rows:
            if paused:
                self._transition(db,row,now,'CANCELED_PAUSE','manual_pause')
            elif now>=row['expires_at']:
                self._transition(db,row,now,'EXPIRED','review_window_elapsed')
            elif self._latest(db,row['symbol'])!=row['source_event_id']:
                self._transition(db,row,now,'SUPERSEDED','newer_shadow_observation')

    @staticmethod
    def _view(row):
        item=dict(row)
        item={k:item[k] for k in ('id','source_event_id','symbol','category','bar_date','direction','dedup_key','state')} | {
            'created_at_utc':iso(row['created_at']),'updated_at_utc':iso(row['updated_at']),
            'source_finished_at_utc':iso(row['source_finished_at']),'expires_at_utc':iso(row['expires_at']),
            'evidence':json.loads(row['evidence']),
            'review_is_execution_approval':False,**flags()}
        item['notification_preview']=notification(item)
        return item

    def from_shadow(self,event_id,paused):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            self._sweep(db,now,paused)
            old=db.execute('SELECT * FROM paper_proposals WHERE source_event_id=?',(event_id,)).fetchone()
            if old is not None:
                return {'created':False,'reason':'same_source_event','proposal':self._view(old)}
            if paused:
                # Persiste cancelaciones observadas antes de rechazar una creación.
                db.commit()
                raise ProposalError('manual_pause')
            source=db.execute('SELECT * FROM shadow_evaluations WHERE id=?',(event_id,)).fetchone()
            if source is None:
                raise ProposalError('shadow_event_not_found',404)
            if self._latest(db,source['symbol'])!=event_id:
                raise ProposalError('source_is_not_latest_observation')
            data=source_data(source,now)
            old=db.execute('SELECT * FROM paper_proposals WHERE symbol=? AND bar_date=?',
                           (data['symbol'],data['bar_date'])).fetchone()
            if old is not None:
                return {'created':False,'reason':'symbol_bar_already_reserved','proposal':self._view(old)}
            result=db.execute('''INSERT INTO paper_proposals
                (source_event_id,symbol,category,bar_date,direction,dedup_key,state,created_at,
                 updated_at,source_finished_at,expires_at,evidence)
                VALUES(?,?,?,?,?,?,'PENDING_REVIEW',?,?,?,?,?)''',
                (event_id,data['symbol'],data['category'],data['bar_date'],data['direction'],data['dedup_key'],
                 now,now,data['source_finished_at'],data['expires_at'],
                 json.dumps(data['evidence'],ensure_ascii=False,allow_nan=False,separators=(',',':'))))
            id_=result.lastrowid
            self._audit(db,id_,now,None,'PENDING_REVIEW','created_from_shadow')
            return {'created':True,'reason':'created_from_shadow','proposal':self._view(self._get(db,id_))}

    def review(self,proposal_id,action,paused):
        if action not in ('acknowledge','dismiss'):
            raise ProposalError('unknown_review_action',400)
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            self._sweep(db,now,paused)
            row=self._get(db,proposal_id)
            target='ACKNOWLEDGED' if action=='acknowledge' else 'DISMISSED'
            if row['state']==target:
                return {'review_applied':False,'reason':'already_in_requested_state','proposal':self._view(row)}
            if row['state']=='PENDING_REVIEW' or (row['state']=='ACKNOWLEDGED' and action=='dismiss'):
                self._transition(db,row,now,target,'user_acknowledged_notice' if action=='acknowledge' else 'user_dismissed')
                return {'review_applied':True,'reason':'review_recorded','proposal':self._view(self._get(db,proposal_id))}
            return {'review_applied':False,'reason':'proposal_not_reviewable','proposal':self._view(row)}

    def get(self,proposal_id,paused):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            self._sweep(db,now,paused)
            return self._view(self._get(db,proposal_id))

    def list(self,paused,limit=20,state=None,before_id=None):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            self._sweep(db,now,paused)
            cond,params=[],[]
            if state is not None:
                cond.append('state=?')
                params.append(state)
            if before_id is not None:
                cond.append('id<?')
                params.append(before_id)
            where=' WHERE '+' AND '.join(cond) if cond else ''
            rows=db.execute('SELECT * FROM paper_proposals'+where+' ORDER BY id DESC LIMIT ?',
                            (*params,limit+1)).fetchall()
            items=[self._view(row) for row in rows[:limit]]
            return {'count':len(items),'proposals':items,
                    'next_before_id':items[-1]['id'] if len(rows)>limit else None}

    def audit(self,proposal_id,paused):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            self._sweep(db,now,paused)
            self._get(db,proposal_id)
            rows=db.execute('SELECT * FROM paper_proposal_audit WHERE proposal_id=? ORDER BY id',
                            (proposal_id,)).fetchall()
            return {'proposal_id':proposal_id,'events':[
                {'id':r['id'],'at_utc':iso(r['changed_at']),'old_state':r['old_state'],
                 'new_state':r['new_state'],'reason':r['reason']} for r in rows]}

    def status(self,paused):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            self._sweep(db,now,paused)
            rows=db.execute('SELECT state,COUNT(*) AS n FROM paper_proposals GROUP BY state').fetchall()
            counts={r['state']:r['n'] for r in rows}
            return {'counts':counts,'total':sum(counts.values()),
                    'pending_reviews':counts.get('PENDING_REVIEW',0),
                    'paused':paused,'source_max_age_seconds':SOURCE_MAX_AGE,
                    'review_window_seconds_from_observation':REVIEW_WINDOW,
                    'review_mode':'manual_acknowledgment_only',
                    'deduplication_scope':'one_symbol_one_closed_bar_including_terminal_states',
                    **flags()}
