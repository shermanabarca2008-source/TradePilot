"""Copia SQLite consistente, en pausa y sin planificador activo."""
import argparse
from contextlib import closing
from pathlib import Path
import os
import shutil
import sqlite3
from app.mobile_settings.store import ControlStore
from app.scheduled_monitor.store import ScheduleStore, worker_lock
from app.mobile_settings.integration import ensure_gate
from app.scheduled_monitor.service import enabled_for_review

DATA = Path(__file__).resolve().parents[1] / 'data'
KNOWN = {
    'mobile_settings.sqlite3', 'scheduled_monitor.sqlite3',
    'shadow_evaluations.sqlite3', 'twelve_data_credits.sqlite3',
    'market_news_credits.sqlite3', 'paper_preflight_credits.sqlite3',
}


def export(destination, source=DATA):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination == source or source in destination.parents:
        raise ValueError('destination_must_be_outside_data')
    ensure_gate()
    if not enabled_for_review():
        raise ValueError('disable_submission_first')
    with worker_lock(ScheduleStore(source / 'scheduled_monitor.sqlite3').lock_path):
        if ControlStore(source / 'mobile_settings.sqlite3').read()['persistent_paused'] is not True:
            raise ValueError('pause_first')
        # No omitir silenciosamente bases nuevas.
        present = {p.name for p in source.iterdir()
                   if p.suffix in ('.db', '.sqlite', '.sqlite3')}
        if not present <= KNOWN:
            raise ValueError('unknown_database')
        destination.mkdir(mode=0o700, parents=False, exist_ok=False)
        try:
            for name in sorted(present):
                src, dst = source / name, destination / name
                if not src.is_file() or src.is_symlink():
                    raise ValueError('invalid_database')
                fd = os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
                with closing(sqlite3.connect(src.as_uri() + '?mode=ro', uri=True, timeout=3)) as inp, \
                     closing(sqlite3.connect(dst, timeout=3)) as out:
                    inp.backup(out)
                    if out.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                        raise ValueError('sqlite_check_failed')
            return sorted(present)
        except BaseException:
            shutil.rmtree(destination)
            raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        for name in export(args.destination):
            print(name)
    except Exception:
        parser.exit(1, 'Exportación fallida. Pausa y detén todos los procesos; revisa destino y bases.\n')
