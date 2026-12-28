"""Orquestación de la sesión manual. No se publica ninguna ruta de escritura."""
from datetime import datetime,timezone
from pathlib import Path
from app.risk.policy import pause
from app.risk.engine import utc
from app.paper_preflight import routes as preflight
from app.paper_preflight.client import ReadError
from app.paper_proposals.model import ProposalError
from app.paper_submission.client import (PaperSubmissionClient, BeforeSendPaused, enabled, fingerprint,
                                          validate_account, validate_sell_position)
from app.paper_submission.model import (SubmissionError, make_draft, revalidate,
                                        observe, require, envelope, MIN_SEND_SECONDS)
from app.paper_submission.store import SubmissionStore

MOBILE_PAUSE_GATE_VERSION=1

def now():
    return datetime.now(timezone.utc)

def phrase(draft):
    return f"CONFIRMO PAPER {draft['proposal_id']}"

class SubmissionService:
    def __init__(self,store=None,client_factory=PaperSubmissionClient,
                 check=None,clock=now,enabled_fn=enabled,pause_fn=pause,guarded=None):
        self.store=store if store is not None else SubmissionStore(
            Path(__file__).resolve().parents[2]/'data'/'shadow_evaluations.sqlite3')
        self.client_factory=client_factory
        self.check=check if check is not None else preflight.check
        self.clock=clock
        self.enabled=enabled_fn
        self.paused=pause_fn
        self.guarded=guarded if guarded is not None else preflight.guarded

    def _ready(self):
        require(self.enabled(),'paper_submission_disabled')
        require(not self.paused(),'manual_pause')

    def _fresh(self,proposal_id):
        p=self.store.get(proposal_id,self.paused())
        require(not self.paused() and p['state']=='ACKNOWLEDGED','proposal_no_longer_eligible')
        result=self.check(proposal_id=proposal_id)
        if result.get('status')!='CHECKS_PASS_REVIEW_ONLY':
            # Motivos del preflight; no propagar respuestas completas ni claves.
            reasons=result.get('reasons',[])
            safe=[r for r in reasons if isinstance(r,str) and r.isascii() and r.replace('_','').isalnum() and len(r)<=100]
            error=SubmissionError('preflight_blocked')
            error.preflight_reasons=safe
            raise error
        return make_draft(p,result,self.clock())

    def _account_check(self,client,order,expected):
        raw=client.account_raw()
        require(fingerprint(raw)==expected,'paper_account_changed')
        validate_account(raw,order)
        if order['side']=='sell':
            validate_sell_position(client.position_raw(order['symbol']),order)

    def _prepare(self,proposal_id,client,account):
        self.store.eligible(proposal_id,account)
        draft=self._fresh(proposal_id)
        self._account_check(client,draft['order'],account)
        require(self.clock()<utc(draft['approval_deadline_utc']),'preflight_expired')
        return draft

    def preview(self,proposal_id):
        require(not self.paused(),'manual_pause')
        client=self.client_factory()
        account=fingerprint(client.account_raw())
        draft=self._prepare(proposal_id,client,account)
        return envelope(status='PREVIEW_ONLY',draft=draft,request_attempted=False,
                        human_confirmation_required=True)

    def submit(self,proposal_id,review):
        """review es una función local: muestra exactamente la orden y devuelve frase escrita."""
        self._ready()
        client=self.client_factory()
        account=fingerprint(client.account_raw())
        draft=self._prepare(proposal_id,client,account)
        # Copia inmutable para el orquestador: el callback recibe solo una copia.
        from copy import deepcopy
        answer=review(deepcopy(draft),phrase(draft))
        approved_at=self.clock()
        if answer!=phrase(draft):
            return envelope(status='NOT_AUTHORIZED',request_attempted=False)
        require(approved_at<utc(draft['approval_deadline_utc']),'approval_expired')
        self._ready()
        # Segunda evaluación completa. Jamás se autoriza otro precio/cantidad.
        fresh=self._fresh(proposal_id)
        expires=revalidate(draft,fresh,self.clock())
        self._account_check(client,draft['order'],account)
        self._ready()
        require((expires-self.clock()).total_seconds()>=MIN_SEND_SECONDS,'fresh_preflight_expired')
        reserved=self.store.reserve(draft,account,self.paused(),expires.timestamp(),
                                    approved_at.timestamp())
        ident=reserved['id']
        # Este punto se alcanza solo después de la reserva persistente.
        try:
            self._ready()
            self.store.verify_before_send(ident,self.paused(),expires.timestamp())
            require((expires-self.clock()).total_seconds()>=MIN_SEND_SECONDS,'fresh_preflight_expired')
            self._ready()
        except (SubmissionError,ProposalError,ValueError):
            row=self.store.finish(ident,'ABORTED_BEFORE_SEND','final_check_failed_before_send')
            return envelope(status=row['state'],submission=row,request_attempted=False)
        try:
            raw=client.submit_once(draft['order'])
            observation=observe(raw,draft['order'])
        except BeforeSendPaused:
            row=self.store.finish(ident,'ABORTED_BEFORE_SEND','mobile_pause_before_post')
            return envelope(status=row['state'],submission=row,request_attempted=False)
        except (SubmissionError,ReadError) as exc:
            row=self.store.finish(ident,'UNKNOWN',exc.reason)
            return envelope(status=row['state'],submission=row,request_attempted=True,
                            reconciliation_required=True)
        # Error de almacenamiento después del POST deja SUBMITTING, bloqueando nuevos envíos.
        row=self.store.finish(ident,'OBSERVED','broker_response_observed',observation)
        return envelope(status=row['state'],submission=row,request_attempted=True,
                        reconciliation_required=row['blocks_new_submissions'])

    def reconcile(self,ident):
        """GET únicamente, incluso en pausa/disabled. Una ausencia no libera la reserva."""
        def run():
            client=self.client_factory()
            account=fingerprint(client.account_raw())
            row=self.store.lookup(ident,account)
            if row['state']=='ABORTED_BEFORE_SEND':
                return envelope(status='ABORTED_BEFORE_SEND',submission=row,request_attempted=False)
            raw=client.order_lookup(row['order']['client_order_id'])
            if raw is None:
                return envelope(status='NOT_FOUND_AT_QUERY',submission=row,
                                still_unresolved=row['blocks_new_submissions'],request_attempted=False,
                                absence_is_not_retry_authorization=True)
            observation=observe(raw,row['order'])
            row=self.store.finish(ident,'OBSERVED','broker_order_reconciled',observation)
            return envelope(status=row['state'],submission=row,request_attempted=False,
                            still_unresolved=row['blocks_new_submissions'])
        return self.guarded(('paper_submission_reconcile',ident),run)

    def status(self):
        return envelope(status='LOCAL_STATUS',submission_opt_in=self.enabled(),paused=self.paused(),
                        writes_only_via_interactive_cli=True,**self.store.status())
