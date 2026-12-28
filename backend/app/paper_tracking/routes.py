"""Lectura local y conciliación explícita (solo GET al bróker)."""
import sqlite3
from fastapi import APIRouter,HTTPException,Query,Path
from app.paper_submission.model import SubmissionError
from app.paper_proposals.model import ProposalError
from .service import TrackingService

router=APIRouter(prefix='/paper/tracking',tags=['Seguimiento de órdenes Paper'])
service=TrackingService()

def local(call,*args):
    try:
        return call(*args)
    except SubmissionError as exc:
        code=404 if exc.reason=='submission_not_found' else 409
        raise HTTPException(code,exc.reason) from None
    except ProposalError as exc:
        raise HTTPException(exc.status,exc.reason) from None
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        raise HTTPException(503,'paper_tracking_store_unavailable') from None

@router.get('/status')
def status():
    return local(service.status)

@router.get('/orders')
def orders(limit:int=Query(20,ge=1,le=100),before_id:int|None=Query(None,ge=1),
           unresolved_only:bool=False):
    return local(service.orders,limit,before_id,unresolved_only)

@router.get('/orders/{submission_id}')
def detail(submission_id:int=Path(...,ge=1)):
    return local(service.detail,submission_id)

@router.get('/orders/{submission_id}/events')
def events(submission_id:int=Path(...,ge=1),limit:int=Query(30,ge=1,le=100),
           before_id:int|None=Query(None,ge=1)):
    return local(service.events,submission_id,limit,before_id)

@router.post('/sync')
def sync(submission_id:int|None=Query(None,ge=1)):
    return local(service.sync,submission_id)
