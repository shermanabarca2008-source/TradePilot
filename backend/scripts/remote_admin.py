"""Administración local por terminal SSH. Nunca transmite el token por HTTP."""
import argparse
import os
import sys
import sqlite3
from app.remote_gateway.server import TOKEN_PATH, allowed_host
from app.mobile_settings.auth import TokenFile
from app.mobile_settings.integration import ensure_gate
from app.mobile_settings.store import ControlStore, CONFIRM_RESUME, SettingsError
from app.scheduled_monitor.service import enabled_for_review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['init', 'check', 'show-token', 'rotate-token', 'pause', 'resume'])
    args = parser.parse_args()
    token = TokenFile(TOKEN_PATH)
    control = ControlStore()
    try:
        ensure_gate()
        if not enabled_for_review():
            raise ValueError('paper_submission_must_be_disabled')
        if args.action == 'init':
            control.initialize()
            control.set_pause(True)
            token.create()
        elif args.action == 'check':
            allowed_host(os.getenv('TRADEPILOT_REMOTE_HOST', ''))
            token.read()
            control.read()
        elif args.action == 'show-token':
            if not sys.stdout.isatty():
                raise ValueError('requires_private_terminal')
            print(token.read())
            return 0
        elif args.action == 'rotate-token':
            token.create(rotate=True)
        elif args.action == 'pause':
            control.set_pause(True)
        elif args.action == 'resume':
            revision = control.read()['revision']
            if not sys.stdin.isatty() or input('Escribe REANUDAR PAPER para reanudar SOLO el monitor: ') != CONFIRM_RESUME:
                return 1
            control.set_pause(False, revision, CONFIRM_RESUME)
        print('OK. Pausa persistente:', control.read()['persistent_paused'])
        return 0
    except (OSError, ValueError, SettingsError, EOFError, sqlite3.Error):
        print('Operación no disponible. Comprueba configuración, token y pausa.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
