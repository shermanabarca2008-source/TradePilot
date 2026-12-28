"""Preferencias planeadas y pausa persistente compartida, sin dependencias de trading."""
from contextlib import closing
from pathlib import Path
from datetime import datetime,timezone
import os
import sqlite3
import time

SETTINGS_PATH=Path(__file__).resolve().parents[2]/'data'/'mobile_settings.sqlite3'
MODES=frozenset({'manual_confirmation','cancellation_window','automatic'})
CONFIRM_RESUME='REANUDAR PAPER'
SCHEMA="""
CREATE TABLE control_settings(
    id INTEGER PRIMARY KEY CHECK(id=1),
    revision INTEGER NOT NULL CHECK(revision>=1),
    paused INTEGER NOT NULL CHECK(paused IN (0,1)),
    planned_mode TEXT NOT NULL CHECK(planned_mode IN ('manual_confirmation','cancellation_window','automatic')),
    planned_capital_usd INTEGER NOT NULL CHECK(planned_capital_usd BETWEEN 100 AND 300),
    planned_cancel_seconds INTEGER NOT NULL CHECK(planned_cancel_seconds BETWEEN 30 AND 300),
    updated_at INTEGER NOT NULL
);
CREATE TABLE control_audit(
    revision INTEGER PRIMARY KEY,
    action TEXT NOT NULL CHECK(action IN ('INITIALIZED','PREFERENCES','PAUSED','RESUMED')),
    paused INTEGER NOT NULL,
    planned_mode TEXT NOT NULL,
    planned_capital_usd INTEGER NOT NULL,
    planned_cancel_seconds INTEGER NOT NULL,
    changed_at INTEGER NOT NULL
);
"""

class SettingsError(Exception):
    def __init__(self,reason,status=409):
        super().__init__(reason)
        self.reason,self.status=reason,status

def need(condition,reason='invalid_settings',status=400):
    if not condition:
        raise SettingsError(reason,status)

def valid_int(v,lo,hi):
    return type(v) is int and lo<=v<=hi

def validate_preferences(mode,capital,window):
    need(isinstance(mode,str) and mode in MODES,'invalid_planned_mode')
    need(valid_int(capital,100,300),'invalid_planned_capital')
    need(valid_int(window,30,300),'invalid_cancellation_window')

def validate_revision(revision):
    need(valid_int(revision,1,2**63-2),'invalid_revision')

def raw_state(row,clock):
    need(row is not None,'control_state_missing',503)
    try:
        need(row['id']==1 and valid_int(row['revision'],1,2**63-2)
             and type(row['paused']) is int and row['paused'] in (0,1)
             and type(row['updated_at']) is int and 0<=row['updated_at']<=int(clock()),
             'control_state_invalid_or_clock_regressed',503)
        validate_preferences(row['planned_mode'],row['planned_capital_usd'],row['planned_cancel_seconds'])
        return {k:row[k] for k in ('revision','paused','planned_mode','planned_capital_usd',
                                  'planned_cancel_seconds','updated_at')}
    except SettingsError as exc:
        raise SettingsError(exc.reason,503) from None

def view(state):
    return {**{k:state[k] for k in ('revision','planned_mode','planned_capital_usd','planned_cancel_seconds')},
            'persistent_paused':bool(state['paused']),
            'updated_at_utc':datetime.fromtimestamp(state['updated_at'],timezone.utc).isoformat()}

class ControlStore:
    def __init__(self,path=None,clock=time.time):
        self.path=Path(SETTINGS_PATH if path is None else path)
        self.clock=clock

    def _connect(self,write=False):
        # No creación implícita: si se pierde el estado, la puerta de seguridad falla cerrada.
        mode='rw' if write else 'ro'
        db=sqlite3.connect(self.path.resolve().as_uri()+'?mode='+mode,uri=True,timeout=3)
        db.row_factory=sqlite3.Row
        if write:
            try:
                db.execute('PRAGMA synchronous=FULL')
            except Exception:
                db.close()
                raise
        return db

    def _read(self,db):
        state=raw_state(db.execute('SELECT * FROM control_settings WHERE id=1').fetchone(),self.clock)
        # Detecta ausencia/regresión del estado respecto del último registro de auditoría.
        audit=db.execute('SELECT * FROM control_audit ORDER BY revision DESC LIMIT 1').fetchone()
        need(audit is not None and audit['revision']==state['revision']
             and audit['changed_at']==state['updated_at']
             and all(audit[k]==state[k] for k in ('paused','planned_mode','planned_capital_usd','planned_cancel_seconds')),
             'control_audit_inconsistent',503)
        return state

    @staticmethod
    def _audit(db,state,action):
        db.execute('INSERT INTO control_audit VALUES(?,?,?,?,?,?,?)',
                   (state['revision'],action,state['paused'],state['planned_mode'],
                    state['planned_capital_usd'],state['planned_cancel_seconds'],state['updated_at']))

    def initialize(self):
        """Únicamente la herramienta local inicia una base nueva, en pausa."""
        self.path.parent.mkdir(parents=True,exist_ok=True)
        try:
            fd=os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        except FileExistsError:
            return self.read()
        os.close(fd)
        with closing(self._connect(True)) as db,db:
            # executescript ejecuta BEGIN de forma explícita, con el estado y el audit en la misma transacción.
            db.executescript('BEGIN IMMEDIATE;'+SCHEMA)
            ts=int(self.clock())
            db.execute('INSERT INTO control_settings VALUES(1,1,1,?,?,?,?)',
                       ('manual_confirmation',300,60,ts))
            state=raw_state(db.execute('SELECT * FROM control_settings WHERE id=1').fetchone(),self.clock)
            self._audit(db,state,'INITIALIZED')
            return view(state)

    def read(self):
        with closing(self._connect()) as db:
            db.execute('BEGIN')
            return view(self._read(db))

    def _commit(self,db,state,action,changes):
        if all(state[k]==v for k,v in changes.items()):
            return view(state)
        new={**state,**changes,'revision':state['revision']+1,'updated_at':int(self.clock())}
        validate_revision(new['revision'])
        need(new['updated_at']>=state['updated_at'],'control_clock_regressed',503)
        db.execute('UPDATE control_settings SET revision=?,paused=?,planned_mode=?,planned_capital_usd=?,'
                   'planned_cancel_seconds=?,updated_at=? WHERE id=1',
                   (new['revision'],new['paused'],new['planned_mode'],new['planned_capital_usd'],
                    new['planned_cancel_seconds'],new['updated_at']))
        self._audit(db,new,action)
        return view(new)

    def preferences(self,revision,mode,capital,window):
        validate_revision(revision)
        validate_preferences(mode,capital,window)
        with closing(self._connect(True)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            state=self._read(db)
            need(revision==state['revision'],'settings_revision_conflict',409)
            return self._commit(db,state,'PREFERENCES',{'planned_mode':mode,
                 'planned_capital_usd':capital,'planned_cancel_seconds':window})

    def set_pause(self,paused,revision=None,confirmation=None):
        need(type(paused) is bool,'invalid_pause')
        if not paused:
            validate_revision(revision)
            need(confirmation==CONFIRM_RESUME,'resume_confirmation_required')
        elif revision is not None or confirmation is not None:
            need(False,'pause_does_not_accept_revision_or_confirmation')
        with closing(self._connect(True)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            state=self._read(db)
            if not paused:
                need(revision==state['revision'],'settings_revision_conflict',409)
            return self._commit(db,state,'PAUSED' if paused else 'RESUMED',{'paused':int(paused)})

def persisted_pause():
    try:
        return ControlStore().read()['persistent_paused'] is not False
    except (SettingsError,sqlite3.Error,OSError,ValueError,KeyError,TypeError,OverflowError):
        return True
