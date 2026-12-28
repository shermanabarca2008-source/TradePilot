"""Diario persistente con reserva previa al envío. Comparte BD con propuestas."""
from contextlib import closing
import json
import re
from app.paper_proposals.store import ProposalStore
from app.paper_proposals.model import ProposalError
from app.paper_submission.model import SubmissionError, validate_payload, TERMINAL_BROKER, require
from app.shadow.journal import iso

SCHEMA="""
CREATE TABLE IF NOT EXISTS paper_submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id INTEGER NOT NULL UNIQUE REFERENCES paper_proposals(id),
    client_order_id TEXT NOT NULL UNIQUE,
    account_fingerprint TEXT NOT NULL,
    dedup_key TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL CHECK(state IN ('SUBMITTING','UNKNOWN','OBSERVED','ABORTED_BEFORE_SEND')),
    order_json TEXT NOT NULL,
    approved_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    reason TEXT NOT NULL,
    observation_json TEXT
);
CREATE TABLE IF NOT EXISTS paper_submission_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id INTEGER NOT NULL REFERENCES paper_submissions(id),
    changed_at INTEGER NOT NULL,
    state TEXT NOT NULL,
    reason TEXT NOT NULL
);
"""

def dump(obj):
    return json.dumps(obj,allow_nan=False,separators=(',',':'),sort_keys=True)

class SubmissionStore(ProposalStore):
    def _connect(self):
        db=super()._connect()
        try:
            db.executescript(SCHEMA)
            # La reserva no se considera válida hasta que el COMMIT termine.
            db.execute('PRAGMA synchronous=FULL')
            return db
        except Exception:
            db.close()
            raise

    def _now(self,db):
        ts=super()._now(db)
        maximum=db.execute('SELECT MAX(updated_at) FROM paper_submissions').fetchone()[0]
        require(maximum is None or maximum<=ts,'submission_clock_regression')
        return ts

    @staticmethod
    def _row(db,ident):
        row=db.execute('SELECT * FROM paper_submissions WHERE id=?',(ident,)).fetchone()
        require(row is not None,'submission_not_found')
        return row

    @staticmethod
    def _observe(row):
        return json.loads(row['observation_json']) if row['observation_json'] else None

    @classmethod
    def unresolved(cls,row):
        if row['state'] in ('SUBMITTING','UNKNOWN'):
            return True
        if row['state']=='OBSERVED':
            obs=cls._observe(row)
            return not (obs and obs.get('terminal') is True and obs.get('broker_status') in TERMINAL_BROKER)
        return False

    @classmethod
    def view(cls,row):
        return {'id':row['id'],'proposal_id':row['proposal_id'],'state':row['state'],
                'order':json.loads(row['order_json']),'reason':row['reason'],
                'approved_at_utc':iso(row['approved_at']),'updated_at_utc':iso(row['updated_at']),
                'observation':cls._observe(row),'blocks_new_submissions':cls.unresolved(row),
                'mode':'paper','live_trading_enabled':False}

    @staticmethod
    def _audit_event(db,ident,now,state,reason):
        db.execute('INSERT INTO paper_submission_audit(submission_id,changed_at,state,reason) VALUES(?,?,?,?)',
                   (ident,now,state,reason))

    def _gate(self,db,proposal_id,account):
        require(isinstance(account,str) and re.fullmatch(r'[0-9a-f]{64}',account),
                'paper_account_identity_unverified')
        # Un diario queda ligado a una sola cuenta Paper; no se reinicia para eludirlo.
        for row in db.execute('SELECT * FROM paper_submissions'):
            require(row['account_fingerprint']==account,'paper_account_changed')
            require(row['proposal_id']!=proposal_id,'proposal_already_reserved')
            require(not self.unresolved(row),'unresolved_submission_exists')

    def eligible(self,proposal_id,account):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            self._now(db)
            self._gate(db,proposal_id,account)

    def _verify_proposal(self,db,now,proposal_id,key,order,paused):
        self._sweep(db,now,paused)
        p=self._get(db,proposal_id)
        require(not paused and p['state']=='ACKNOWLEDGED'
                and p['dedup_key']==key and p['symbol']==order['symbol']
                and order['client_order_id']=='tp-p-'+key[:40]
                and (p['direction'],order['side']) in
                    (('ENTRY_REVIEW','buy'),('EXIT_REVIEW','sell')),'proposal_no_longer_eligible')

    def reserve(self,draft,account,paused,expires,approved_at):
        order=validate_payload(draft['order'])
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            require(now-45<=approved_at<=now+1 and now+3<=expires,'approval_or_preflight_expired')
            self._gate(db,draft['proposal_id'],account)
            self._verify_proposal(db,now,draft['proposal_id'],draft['dedup_key'],order,paused)
            cur=db.execute("""INSERT INTO paper_submissions
                (proposal_id,client_order_id,account_fingerprint,dedup_key,state,order_json,
                 approved_at,updated_at,reason) VALUES(?,?,?,?,'SUBMITTING',?,?,?,?)""",
                (draft['proposal_id'],order['client_order_id'],account,draft['dedup_key'],
                 dump(order),int(approved_at),now,'reserved_before_network'))
            ident=cur.lastrowid
            self._audit_event(db,ident,now,'SUBMITTING','reserved_before_network')
            v=self.view(self._row(db,ident))
        return v  # Se devuelve exclusivamente después del COMMIT.

    def verify_before_send(self,ident,paused,expires):
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            row=self._row(db,ident)
            require(row['state']=='SUBMITTING' and now+3<=expires,'reserved_send_no_longer_valid')
            self._verify_proposal(db,now,row['proposal_id'],row['dedup_key'],json.loads(row['order_json']),paused)

    def finish(self,ident,state,reason,observation=None):
        require(state in ('UNKNOWN','OBSERVED','ABORTED_BEFORE_SEND'),'submission_state_invalid')
        require(isinstance(reason,str) and re.fullmatch(r'[a-z0-9_]{1,100}',reason),'submission_reason_invalid')
        with closing(self._connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            now=self._now(db)
            row=self._row(db,ident)
            old=self._observe(row)
            # Nunca retroceder una confirmación a una ausencia de respuesta; no se reabre un caso terminal.
            if row['state']=='ABORTED_BEFORE_SEND' or (row['state']=='OBSERVED' and not self.unresolved(row)):
                return self.view(row)
            if row['state']=='OBSERVED' and state!='OBSERVED':
                return self.view(row)
            if state=='ABORTED_BEFORE_SEND':
                require(row['state']=='SUBMITTING','submission_state_invalid')
            if state=='OBSERVED':
                require(isinstance(observation,dict),'observation_missing')
                if old:
                    from app.risk.policy import number
                    require(old['broker_order_id']==observation['broker_order_id']
                            and number(observation['filled_qty'])>=number(old['filled_qty']),
                            'broker_observation_regressed')
            db.execute('UPDATE paper_submissions SET state=?,updated_at=?,reason=?,observation_json=? WHERE id=?',
                       (state,now,reason,dump(observation) if observation else None,ident))
            self._audit_event(db,ident,now,state,reason)
            return self.view(self._row(db,ident))

    def lookup(self,ident,account=None):
        with closing(self._connect()) as db:
            row=self._row(db,ident)
            if account is not None:
                require(row['account_fingerprint']==account,'paper_account_changed')
            return self.view(row)

    def status(self):
        with closing(self._connect()) as db:
            rows=db.execute('SELECT * FROM paper_submissions ORDER BY id DESC').fetchall()
            return {'total':len(rows),'unresolved':sum(self.unresolved(r) for r in rows),
                    'recent':[self.view(r) for r in rows[:20]],
                    'account_bound':bool(rows)}
