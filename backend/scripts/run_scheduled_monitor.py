"""Planificador explícito Linux: observar, no operar. --status no usa red."""
import argparse
import json
import sqlite3
import sys
import time
from app.mobile_settings.store import SettingsError
from app.scheduled_monitor.service import Monitor, flags
from app.scheduled_monitor.store import ScheduleError, worker_lock

def emit(data):
    print(json.dumps(data,ensure_ascii=False,indent=2),flush=True)

def run(monitor,continuous=False,sleep=time.sleep,output=emit):
    with worker_lock(monitor.store.lock_path):
        monitor.gate()
        monitor.store.recover()
        previous=None
        while True:
            data=monitor.tick()
            state=data['status']
            if data['cycle_reserved'] or state!=previous or not continuous:
                output(data)
            previous=state
            if state in ('ERROR','SUBMISSION_ENABLED'):
                return 1
            if not continuous:
                return 0
            # Releer pausa compartida periódicamente; si se reanuda desde Android,
            # el siguiente ciclo seguirá sujeto al reloj y a la cuota persistentes.
            sleep(15)

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--status',action='store_true')
    group.add_argument('--once',action='store_true')
    group.add_argument('--run',action='store_true')
    args=parser.parse_args(argv)
    monitor=Monitor()
    try:
        if not (args.once or args.run):
            emit(monitor.status())
            return 0
        return run(monitor,args.run)
    except KeyboardInterrupt:
        emit({**flags(),'status':'STOPPED','incomplete_cycle_not_retried':True})
        return 0
    except (ScheduleError,SettingsError,sqlite3.Error,OSError,ValueError):
        # Solo un motivo seguro de nuestro propio dominio; no imprimir errores de proveedor.
        emit({**flags(),'status':'MONITOR_UNAVAILABLE_OR_ALREADY_RUNNING',
              'detail':'Comprueba bloqueo, reloj, configuración y diario local.'})
        return 1

if __name__=='__main__':
    sys.exit(main())
