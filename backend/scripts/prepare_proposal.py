"""Una evaluación local seguida, si corresponde, de una prepropuesta.
No envía órdenes, no reintenta y no necesita credenciales.
"""
import argparse
import json
import sys
import httpx

BASE='http://127.0.0.1:8000'


def safe(data,proposal=False):
    return (isinstance(data,dict)
            and data.get('mode')=='paper'
            and all(data.get(k) is False for k in
                    ('submitted_to_broker','order_execution_enabled','live_trading_enabled'))
            and (data.get('execution_authorized') is False if proposal
                 else data.get('observation_is_order_authorization') is False))


def run(client,symbol):
    try:
        r=client.post(BASE+'/shadow/evaluate',params={'symbol':symbol} if symbol else {})
        if r.status_code!=200:
            return 1,{'status':'EVALUATION_NOT_AVAILABLE','http_status':r.status_code,
                      'detail':r.json().get('detail')}
        data=r.json()
        if not safe(data):
            raise ValueError
        event=data['event']
        if (event.get('state')!='RECORDED'
                or data.get('paused_now') is True
                or event.get('decision') not in ('LIMITS_PASS_SIMULATION','REVIEW_EXIT')):
            return 0,{'status':'NO_PROPOSAL','shadow_event_id':event['id'],
                      'decision':event.get('decision'),
                      'reason_codes':(event.get('observation') or {}).get('reason_codes',[]),
                      'order_execution_enabled':False,'submitted_to_broker':False}
        ident=event['id']
        if type(ident) is not int or ident<1:
            raise ValueError
        r=client.post(BASE+'/paper/proposals/from-shadow',params={'event_id':ident})
        if r.status_code!=200:
            return (0 if r.status_code==409 else 1),{
                'status':'PROPOSAL_NOT_CREATED','http_status':r.status_code,'detail':r.json().get('detail'),
                'shadow_event_id':ident}
        proposal=r.json()
        if not safe(proposal,proposal=True):
            raise ValueError
        return 0,proposal
    except (httpx.HTTPError,ValueError,KeyError,TypeError,AttributeError):
        return 1,{'status':'LOCAL_RESPONSE_UNAVAILABLE_OR_INVALID'}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbol',help='Omitir para seleccionar desde el scanner existente.')
    args=parser.parse_args(argv)
    with httpx.Client(timeout=200.0,follow_redirects=False,trust_env=False) as client:
        status,data=run(client,args.symbol)
    print(json.dumps(data,ensure_ascii=False,indent=2))
    return status


if __name__=='__main__':
    sys.exit(main())
