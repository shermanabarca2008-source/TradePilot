"""Seguimiento Paper de solo lectura con presupuesto compartido.
Modo directo (no requiere Uvicorn). Sin autorización de envío ni red oculta.
"""
import argparse
import json
import sqlite3
import sys
import time
from fastapi import HTTPException
from app.paper_submission.model import SubmissionError
from app.paper_proposals.model import ProposalError
from app.paper_tracking.service import TrackingService
from app.paper_tracking.model import flags

def positive(value):
    try:
        n=int(value)
        if n>=1:
            return n
    except ValueError:
        pass
    raise argparse.ArgumentTypeError('Se requiere entero positivo.')

def output(data):
    print(json.dumps(data,ensure_ascii=False,indent=2),flush=True)

def main(argv=None,service=None,sleep=time.sleep):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--submission-id',type=positive,help='Omitir para elegir la reserva pendiente más antigua.')
    parser.add_argument('--cycles',type=int,choices=range(1,7),default=1,
                        help='Cantidad máxima de consultas (1 a 6).')
    parser.add_argument('--interval',type=int,choices=range(60,301),default=60,
                        metavar='60..300',help='Segundos entre consultas.')
    args=parser.parse_args(argv)
    service=service or TrackingService()
    try:
        for i in range(args.cycles):
            result=service.sync(args.submission_id)
            output({'cycle':i+1,**result})
            if result['status'] in ('CONFLICT','READ_ERROR','NOT_FOUND'):
                return 2
            if (result['status'] in ('NO_PENDING_SUBMISSIONS','ALREADY_TERMINAL')
                    or not result.get('submission',{}).get('blocks_new_submissions',False)):
                break
            if i+1<args.cycles:
                sleep(args.interval)
        return 0
    except HTTPException as exc:
        output({'status':'BLOCKED','reason':'local_http_'+str(exc.status_code),**flags()})
    except (SubmissionError,ProposalError) as exc:
        output({'status':'BLOCKED','reason':exc.reason,**flags()})
    except KeyboardInterrupt:
        output({'status':'STOPPED',**flags()})
        return 0
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,ArithmeticError):
        output({'status':'LOCAL_STORE_UNAVAILABLE',**flags()})
    return 2

if __name__=='__main__':
    sys.exit(main())
