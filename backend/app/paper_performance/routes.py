"""GET locales; POST refresh únicamente lee dos recursos fijos de Alpaca Paper."""
import sqlite3
from fastapi import APIRouter,HTTPException,Query
from app.paper_submission.model import SubmissionError
from app.paper_proposals.model import ProposalError
from .service import PerformanceService

router=APIRouter(prefix='/paper/performance',tags=['Rendimiento Paper'])
service=PerformanceService()

def local(call,*args):
    try:
        return call(*args)
    except SubmissionError as exc:
        raise HTTPException(409,exc.reason) from None
    except ProposalError as exc:
        raise HTTPException(exc.status,exc.reason) from None
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        raise HTTPException(503,'paper_performance_store_unavailable') from None

@router.get('/status')
def status():
    return local(service.status)

@router.get('/history')
def history():
    return local(service.history)

@router.get('/trades')
def trades(limit:int=Query(20,ge=1,le=100),before_id:int|None=Query(None,ge=1)):
    return local(service.trades,limit,before_id)

@router.post('/refresh')
def refresh():
    return local(service.refresh)
