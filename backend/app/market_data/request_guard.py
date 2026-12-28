"""Caché temporal y presupuesto local persistente para Twelve Data."""
from collections import OrderedDict
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from threading import Lock
import sqlite3
import time


class QuotaExceeded(Exception):
    """No hay presupuesto local para otra solicitud."""


class RequestGuard:
    def __init__(self, db_path, minute_limit=6, daily_limit=700,
                 max_entries=256, clock=time.time):
        self.db_path = Path(db_path)
        self.minute_limit = minute_limit
        self.daily_limit = daily_limit
        self.max_entries = max_entries
        self.clock = clock
        self._cache = OrderedDict()
        self._lock = Lock()
        self._hits = 0
        self._misses = 0

    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.db_path, timeout=5)
        try:
            db.execute('CREATE TABLE IF NOT EXISTS usage '
                       '(minute INTEGER PRIMARY KEY, credits INTEGER NOT NULL)')
        except Exception:
            db.close()
            raise
        return db

    @staticmethod
    def _counts(db, minute):
        start = (minute // 1440) * 1440  # medianoche UTC
        minute_count = db.execute(
            'SELECT COALESCE(SUM(credits), 0) FROM usage WHERE minute = ?',
            (minute,)).fetchone()[0]
        day_count = db.execute(
            'SELECT COALESCE(SUM(credits), 0) FROM usage WHERE minute >= ? AND minute < ?',
            (start, start + 1440)).fetchone()[0]
        return minute_count, day_count

    def _reserve(self):
        with closing(self._connect()) as db, db:
            # Impide que dos procesos reserven el mismo crédito a la vez.
            db.execute('BEGIN IMMEDIATE')
            minute = int(self.clock()) // 60
            current, daily = self._counts(db, minute)
            if daily >= self.daily_limit:
                raise QuotaExceeded('Límite diario local alcanzado; se restablece a las 00:00 UTC.')
            if current >= self.minute_limit:
                raise QuotaExceeded('Límite local por minuto alcanzado; intenta en el siguiente minuto.')
            db.execute('INSERT INTO usage (minute, credits) VALUES (?, 1) '
                       'ON CONFLICT(minute) DO UPDATE SET credits = credits + 1',
                       (minute,))
            # Mantener el día actual y el anterior, sin crecimiento indefinido.
            db.execute('DELETE FROM usage WHERE minute < ?',
                       (((minute // 1440) - 1) * 1440,))

    def run(self, key, ttl, fetch):
        # Una única petición externa a la vez en este proceso; evita duplicados.
        with self._lock:
            now = self.clock()
            entry = self._cache.get(key)
            if entry is not None and now < entry[0]:
                self._hits += 1
                self._cache.move_to_end(key)
                return deepcopy(entry[1])
            self._cache.pop(key, None)
            self._misses += 1
            self._reserve()
            # Los errores no se guardan. La reserva no se devuelve porque el
            # proveedor podría haber recibido y cobrado la petición.
            result = fetch()
            self._cache[key] = (self.clock() + ttl, deepcopy(result))
            while len(self._cache) > self.max_entries:
                self._cache.popitem(last=False)
            return result

    def stats(self):
        with self._lock, closing(self._connect()) as db:
            minute = int(self.clock()) // 60
            current, daily = self._counts(db, minute)
            return {
                'minute_used': current,
                'minute_limit': self.minute_limit,
                'daily_used': daily,
                'daily_limit': self.daily_limit,
                'cache_hits': self._hits,
                'cache_misses': self._misses,
                'cache_entries': sum(expiry > self.clock()
                                     for expiry, _ in self._cache.values()),
                'scope': 'local_backend_only',
                'daily_reset_timezone': 'UTC',
            }
