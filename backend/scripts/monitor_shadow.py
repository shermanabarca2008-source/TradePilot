"""Monitor local y acotado. Ejecuta evaluaciones de sombra, no órdenes."""
import argparse
import sys
import time
import httpx

URL='http://127.0.0.1:8000/shadow/evaluate'


def bounded_int(low,high):
    def parse(value):
        try:
            number=int(value)
        except ValueError:
            raise argparse.ArgumentTypeError('Debe ser entero.') from None
        if not low<=number<=high:
            raise argparse.ArgumentTypeError(f'Rango permitido: {low} a {high}.')
        return number
    return parse


def monitor(client,symbol,cycles,interval_minutes,sleep=time.sleep,output=print):
    params={'symbol':symbol} if symbol else {}
    for i in range(cycles):
        try:
            response=client.post(URL,params=params)
            data=response.json()
            if response.status_code!=200:
                output(f"Evaluacion detenida (HTTP {response.status_code}): {data.get('detail','error local')}")
                return 1
            if (data.get('order_execution_enabled') is not False
                    or data.get('live_trading_enabled') is not False
                    or data.get('submitted_to_broker') is not False
                    or data.get('observation_is_order_authorization') is not False):
                output('Respuesta no reconocida como modo sombra. Monitor detenido.')
                return 1
            event=data['event']
            observation=event.get('observation') or {}
            reused='HISTORICA' if data.get('reused_historical_observation') else 'NUEVA'
            output(f"[{event['finished_at_utc']}] #{event['id']} {event['symbol']} | {reused} | "
                   f"{event['state']} / {event['decision']} | {','.join(observation.get('reason_codes',[]))}")
            if event['state']!='RECORDED':
                output('Evaluacion fallida o vencida. Monitor detenido.')
                return 1
            if ('paper_broker_unavailable' in observation.get('reason_codes',[])
                    or 'strategy_unavailable' in observation.get('reason_codes',[])):
                output('Proveedor no disponible. Monitor detenido sin reintentar.')
                return 1
            if data.get('paused_now') is True:
                output('Pausa manual activa. Monitor detenido.')
                return 0
            if i+1<cycles:
                sleep(interval_minutes*60)
        except (httpx.HTTPError,ValueError,KeyError,TypeError,AttributeError):
            output('No se pudo consultar el backend local. Monitor detenido.')
            return 1
    return 0


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbol',help='Accion/ETF; omitir para usar candidato reciente del scanner.')
    parser.add_argument('--cycles',type=bounded_int(1,24),default=1)
    parser.add_argument('--interval-minutes',type=bounded_int(15,60),default=30)
    args=parser.parse_args(argv)
    try:
        with httpx.Client(timeout=200.0,follow_redirects=False,trust_env=False) as client:
            return monitor(client,args.symbol,args.cycles,args.interval_minutes)
    except KeyboardInterrupt:
        print('\nMonitor local detenido.')
        return 0


if __name__=='__main__':
    sys.exit(main())
