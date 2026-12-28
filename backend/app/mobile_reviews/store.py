"""Revisión local. Comparte el diario y la exclusión transaccional con la CLI."""
from contextlib import closing
from pathlib import Path
from app.paper_proposals.model import ProposalError, STATES, ASSETS
from app.paper_submission.store import SubmissionStore
from app.shadow.journal import iso
from app.risk.policy import pause

PAGE = 20
ACTIONS = ('acknowledge', 'dismiss')
CONFIRMATIONS = {'acknowledge': 'REVISADA PAPER', 'dismiss': 'DESCARTAR PAPER'}
ESTIMATE_KEYS = ('reference_close_usd', 'notional_cap_usd', 'risk_budget_usd',
                 'estimated_loss_at_reference_distance_usd')

def require(condition, reason, status=409):
    if not condition:
        raise ProposalError(reason, status)

class ReviewStore(SubmissionStore):
    def __init__(self, path=None, pause_fn=pause, **kwargs):
        super().__init__(path if path is not None else
                         Path(__file__).resolve().parents[2]/'data'/'shadow_evaluations.sqlite3', **kwargs)
        self.pause_fn = pause_fn

    def _paused(self):
        value = self.pause_fn()
        require(type(value) is bool, 'invalid_pause_state', 503)
        return value

    def _snapshot(self, db, row, paused, now):
        p = self._view(row)
        require(ASSETS.get(p['symbol']) == p['category'] and p['state'] in STATES
                and p['direction'] in ('ENTRY_REVIEW','EXIT_REVIEW')
                and row['created_at'] <= row['updated_at'] <= now
                and row['expires_at'] >= row['created_at'], 'invalid_proposal_record', 503)
        audit = db.execute('SELECT * FROM paper_proposal_audit WHERE proposal_id=? ORDER BY id DESC LIMIT 21',
                           (row['id'],)).fetchall()
        require(bool(audit) and audit[0]['new_state'] == row['state']
                and audit[0]['changed_at'] == row['updated_at'], 'inconsistent_proposal_audit', 503)
        reserved = db.execute('SELECT 1 FROM paper_submissions WHERE proposal_id=?',
                              (row['id'],)).fetchone() is not None
        actions = []
        if not paused and not reserved and now < row['expires_at']:
            if row['state'] == 'PENDING_REVIEW':
                actions = list(ACTIONS)
            elif row['state'] == 'ACKNOWLEDGED':
                actions = ['dismiss']
        ev = p['evidence']
        est = ev['reference_estimate']
        return {**{k:p[k] for k in ('id','symbol','category','direction','state','bar_date',
                                     'source_event_id','created_at_utc','updated_at_utc','expires_at_utc')},
                'review_version': audit[0]['id'], 'has_submission_record': reserved,
                'available_actions': actions,
                'evidence': {**{k:ev[k] for k in ('risk_decision','strategy_hypothesis','reason_codes',
                                                  'ruleset','risk_policy_version')},
                             'reference_estimate': None if est is None else {k:est[k] for k in ESTIMATE_KEYS}},
                'audit': [{'id':a['id'],'at_utc':iso(a['changed_at']),'old_state':a['old_state'],
                           'new_state':a['new_state'],'reason':a['reason']} for a in reversed(audit[:20])],
                'older_audit_events': len(audit)>20}

    def _begin(self, db):
        db.execute('BEGIN IMMEDIATE')
        now = self._now(db)
        paused = self._paused()
        self._sweep(db, now, paused)
        return now, paused

    def page(self, state=None, before=None, limit=PAGE):
        require(state is None or state in STATES,'invalid_state',400)
        require(type(limit) is int and 1<=limit<=PAGE,'invalid_limit',400)
        require(before is None or type(before) is int and before>0,'invalid_cursor',400)
        with closing(self._connect()) as db, db:
            now, paused = self._begin(db)
            conditions, params = [], []
            if state is not None:
                conditions.append('state=?')
                params.append(state)
            if before is not None:
                conditions.append('id<?')
                params.append(before)
            where = ' WHERE '+' AND '.join(conditions) if conditions else ''
            rows = db.execute('SELECT * FROM paper_proposals'+where+' ORDER BY id DESC LIMIT ?',
                              (*params,limit+1)).fetchall()
            items = [self._snapshot(db,row,paused,now) for row in rows[:limit]]
            return {'paused':paused,'generated_at_utc':iso(now),'count':len(items),'items':items,
                    'next_before_id':items[-1]['id'] if len(rows)>limit else None}

    def detail(self, ident):
        with closing(self._connect()) as db, db:
            now, paused = self._begin(db)
            item = self._snapshot(db,self._get(db,ident),paused,now)
            return {'paused':paused,'generated_at_utc':iso(now),'proposal':item}

    def decide(self, ident, action, expected_version, confirmation):
        require(type(action) is str and action in ACTIONS,'invalid_review_action',400)
        require(type(expected_version) is int and 1<=expected_version<=2**63-1,'invalid_review_version',400)
        require(confirmation==CONFIRMATIONS[action],'confirmation_required',400)
        with closing(self._connect()) as db, db:
            now, paused = self._begin(db)
            row = self._get(db,ident)
            item = self._snapshot(db,row,paused,now)
            # La expiración/pausa/reemplazo detectados deben persistir incluso si
            # el cliente conserva una pantalla obsoleta.
            if self._paused():
                self._sweep(db, self._now(db), True)
                db.commit()
                raise ProposalError('manual_pause')
            # El reloj puede avanzar mientras se prepara la respuesta.
            now = self._now(db)
            self._sweep(db, now, False)
            row = self._get(db,ident)
            item = self._snapshot(db,row,False,now)
            if item['review_version'] != expected_version or action not in item['available_actions']:
                db.commit()
                raise ProposalError('review_state_conflict')
            # Última comprobación local. No es una garantía contra una pausa
            # concurrente en otra BD después de este instante.
            final_now = self._now(db)
            final_paused = self._paused()
            if final_paused or final_now >= row['expires_at']:
                self._sweep(db,final_now,final_paused)
                db.commit()
                raise ProposalError('manual_pause' if final_paused else 'review_state_conflict')
            now = final_now
            # No se llama al bróker. La reserva de una orden y esta decisión
            # compiten por el mismo bloqueo de escritura SQLite.
            target = 'ACKNOWLEDGED' if action=='acknowledge' else 'DISMISSED'
            self._transition(db,row,now,target,'mobile_acknowledged_notice' if action=='acknowledge' else 'mobile_dismissed')
            item = self._snapshot(db,self._get(db,ident),False,now)
            return {'paused':False,'generated_at_utc':iso(now),'review_applied':True,'proposal':item}
