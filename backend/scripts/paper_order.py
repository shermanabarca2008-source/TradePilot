"""CLI personal Paper. Sin ruta HTTP de envío ni confirmación mediante pipes."""
import argparse
import json
import sqlite3
import sys
from fastapi import HTTPException
from app.paper_submission.service import SubmissionService
from app.paper_submission.model import SubmissionError,envelope
from app.paper_preflight.client import ReadError
from app.paper_proposals.model import ProposalError

def output(data):
    print(json.dumps(data,ensure_ascii=False,indent=2))

def interactive_review(draft,expected):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SubmissionError('interactive_terminal_required')
    output({'notice':'Se autorizará una única orden limitada DAY con dinero virtual.',
            'draft':draft,'warning':'No hay stop activo; puede quedar pendiente o llenarse parcialmente.'})
    print('Escribe exactamente:',expected,flush=True)
    return input('Confirmación: ').strip()

def positive(value):
    try:
        result=int(value)
        if result>=1:
            return result
    except ValueError:
        pass
    raise argparse.ArgumentTypeError('Se requiere un entero positivo.')

def main(argv=None,service=None):
    parser=argparse.ArgumentParser(description=__doc__)
    cmds=parser.add_subparsers(dest='command',required=True)
    cmds.add_parser('status')
    for cmd in ('preview','submit'):
        cmds.add_parser(cmd).add_argument('--proposal-id',type=positive,required=True)
    cmds.add_parser('reconcile').add_argument('--submission-id',type=positive,required=True)
    args=parser.parse_args(argv)
    try:
        service=service or SubmissionService()
        if args.command=='submit':
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise SubmissionError('interactive_terminal_required')
            data=service.submit(args.proposal_id,interactive_review)
        elif args.command=='preview':
            data=service.preview(args.proposal_id)
        elif args.command=='reconcile':
            data=service.reconcile(args.submission_id)
        else:
            data=service.status()
        output(data)
        return 0 if data['status'] not in ('UNKNOWN','ABORTED_BEFORE_SEND') else 2
    except (SubmissionError,ReadError,ProposalError) as exc:
        output(envelope(status='BLOCKED',reason=exc.reason,
                        preflight_reasons=getattr(exc,'preflight_reasons',[]),
                        instruction='Si se intentó enviar, consultar status y reconcile; no repetir.'))
    except HTTPException as exc:
        output(envelope(status='BLOCKED',reason='preflight_http_'+str(exc.status_code),
                        instruction='Consultar cuota y estado; no repetir un envío reservado.'))
    except (sqlite3.Error,OSError,KeyboardInterrupt,EOFError):
        output(envelope(status='INTERRUPTED_OR_STORE_UNAVAILABLE',
                        instruction='Consultar status y reconcile. No borrar el diario ni repetir el envío.'))
    return 2

if __name__=='__main__':
    sys.exit(main())
