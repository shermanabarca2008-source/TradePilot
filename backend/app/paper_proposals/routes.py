"""Bandeja local. POST crea/revisa registros SQLite; no llama un bróker."""
from pathlib import Path
import sqlite3
from typing import Literal
from fastapi import APIRouter, HTTPException, Query, Path as ApiPath
from app.risk.policy import pause
from .model import ProposalError, flags
from .store import ProposalStore

router=APIRouter(prefix='/paper/proposals',tags=['Propuestas Paper (sin ejecución)'])
store=ProposalStore(Path(__file__).resolve().parents[2]/'data'/'shadow_evaluations.sqlite3')
ReviewAction=Literal['acknowledge','dismiss']
ProposalState=Literal['PENDING_REVIEW','ACKNOWLEDGED','DISMISSED','EXPIRED','CANCELED_PAUSE','SUPERSEDED']


def local(call,*args,**kwargs):
    try:
        return call(*args,**kwargs)
    except ProposalError as exc:
        raise HTTPException(exc.status,detail=exc.reason) from None
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,ArithmeticError):
        raise HTTPException(503,detail='paper_proposal_store_unavailable') from None


@router.get('/status')
def status():
    return local(store.status,pause())


@router.get('')
def proposals(state:ProposalState|None=Query(None),limit:int=Query(20,ge=1,le=100),
              before_id:int|None=Query(None,ge=1)):
    return {**local(store.list,pause(),limit,state,before_id),**flags()}


@router.post('/from-shadow')
def from_shadow(event_id:int=Query(...,ge=1)):
    return {**local(store.from_shadow,event_id,pause()),**flags()}


@router.get('/{proposal_id}')
def proposal(proposal_id:int=ApiPath(...,ge=1)):
    return local(store.get,proposal_id,pause())


@router.post('/{proposal_id}/review')
def review(proposal_id:int=ApiPath(...,ge=1),action:ReviewAction=Query(...)):
    return {**local(store.review,proposal_id,action,pause()),**flags()}


@router.get('/{proposal_id}/audit')
def audit(proposal_id:int=ApiPath(...,ge=1)):
    return {**local(store.audit,proposal_id,pause()),**flags()}
