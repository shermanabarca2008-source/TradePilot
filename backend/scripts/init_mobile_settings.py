"""Inicializar almacenamiento de configuración y token local. Nunca conecta a Alpaca."""
import argparse
import sqlite3
import sys
from app.mobile_settings.integration import ensure_gate
from app.mobile_settings.store import ControlStore,SettingsError
from app.mobile_settings.auth import TokenFile

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--rotate-token',action='store_true',help='revocar el token anterior')
    parser.add_argument('--show-token',action='store_true',help='mostrar token privado en tu terminal')
    args=parser.parse_args()
    try:
        ensure_gate()
        state=ControlStore().initialize()
        token=TokenFile().create(rotate=args.rotate_token)
    except (SettingsError,sqlite3.Error,OSError,ValueError) as exc:
        print('Control no inicializado: '+(exc.reason if isinstance(exc,SettingsError) else 'almacenamiento no disponible'),file=sys.stderr)
        return 1
    print('Configuración local lista.')
    print('Pausa persistente:',state['persistent_paused'])
    print('Revisión:',state['revision'])
    if args.show_token:
        print('Token local privado (NO compartir ni subir a GitHub):')
        print(token)
    else:
        print('Usa --show-token para verlo en tu propia terminal.')
    return 0

if __name__=='__main__':
    sys.exit(main())
