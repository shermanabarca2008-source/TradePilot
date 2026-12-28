"""Parche mínimo de integración; conserva código anterior y aísla las pruebas."""
from pathlib import Path
import argparse
import sys

def replace_once(source,old,new):
    if new in source:
        if source.count(new)!=1:
            raise ValueError('parche duplicado')
        return source
    if source.count(old)!=1:
        raise ValueError('el archivo no coincide con la versión esperada')
    return source.replace(old,new,1)

def patch_policy(source):
    return replace_once(source,'''def pause():
    """Una configuración no reconocida también activa la pausa."""
    value = os.getenv('TRADEPILOT_RISK_PAUSED', 'false').strip().lower()
    return value != 'false'
''','''MOBILE_PAUSE_GATE_VERSION=1

def pause():
    """Env o pausa persistente; almacenamiento ausente/inválido bloquea."""
    from app.mobile_settings.store import persisted_pause
    value = os.getenv('TRADEPILOT_RISK_PAUSED', 'false').strip().lower()
    return value != 'false' or persisted_pause()
''')

def patch_client(source):
    source=replace_once(source,'''from app.paper_preflight.checks import FEE

PAPER_URL''','''from app.paper_preflight.checks import FEE
from app.risk.policy import pause

MOBILE_PAUSE_GATE_VERSION=1

class BeforeSendPaused(SubmissionError):
    """El adaptador aún no intentó ninguna solicitud al bróker."""

PAPER_URL''')
    return replace_once(source,'''        validate_payload(order)
        try:
            res=httpx.post(PAPER_URL+'/orders',json=order,''','''        validate_payload(order)
        if pause():
            raise BeforeSendPaused('mobile_pause_before_post')
        try:
            res=httpx.post(PAPER_URL+'/orders',json=order,''')

def patch_submission(source):
    source=replace_once(source,
        'from app.paper_submission.client import (PaperSubmissionClient, enabled, fingerprint,',
        'from app.paper_submission.client import (PaperSubmissionClient, BeforeSendPaused, enabled, fingerprint,')
    source=replace_once(source,'\ndef now():\n    return datetime.now(timezone.utc)',
        '\nMOBILE_PAUSE_GATE_VERSION=1\n\ndef now():\n    return datetime.now(timezone.utc)')
    return replace_once(source,'''            observation=observe(raw,draft['order'])
        except (SubmissionError,ReadError) as exc:''','''            observation=observe(raw,draft['order'])
        except BeforeSendPaused:
            row=self.store.finish(ident,'ABORTED_BEFORE_SEND','mobile_pause_before_post')
            return envelope(status=row['state'],submission=row,request_attempted=False)
        except (SubmissionError,ReadError) as exc:''')

FIXTURE='''
# Fase 6.3: ninguna prueba debe leer o cambiar el control de la cuenta del usuario.
@pytest.fixture(autouse=True)
def isolated_mobile_control_state(monkeypatch,tmp_path):
    from app.mobile_settings import store
    monkeypatch.setattr(store,'SETTINGS_PATH',tmp_path/'mobile_settings.sqlite3')
    monkeypatch.setenv('TRADEPILOT_RISK_PAUSED','false')
    control=store.ControlStore()
    initial=control.initialize()
    control.set_pause(False,initial['revision'],store.CONFIRM_RESUME)
    return control
'''

def patch_tests(source):
    if source.count(FIXTURE)==1:
        return source
    if 'isolated_mobile_control_state' in source:
        raise ValueError('fixture personalizada; revisar')
    if 'import pytest' not in source:
        raise ValueError('conftest.py inesperado')
    return source.rstrip()+'\n'+FIXTURE

def build_plan(root):
    plan=[]
    for name,fn in [('app/risk/policy.py',patch_policy),('app/paper_submission/client.py',patch_client),
                    ('app/paper_submission/service.py',patch_submission),('tests/conftest.py',patch_tests)]:
        path=root/name
        try:
            plan.append((path,fn(path.read_text())))
        except (OSError,ValueError) as exc:
            raise ValueError(f'{name}: {exc}') from None
    return plan

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    try:
        plan=build_plan(root)
    except ValueError as exc:
        print(f'NO INSTALADO: {exc}',file=sys.stderr)
        return 1
    for path,src in plan:
        changed=path.read_text()!=src
        print(('CAMBIO: ' if changed else 'OK: ')+str(path.relative_to(root)))
        if args.apply and changed:
            path.write_text(src)
    print('Parche aplicado.' if args.apply else 'Comprobación válida. Usa --apply para instalar.')
    return 0

if __name__=='__main__':
    sys.exit(main())
