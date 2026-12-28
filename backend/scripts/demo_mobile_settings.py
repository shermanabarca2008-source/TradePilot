"""Demostración sin datos reales, credenciales ni proveedores."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
from unittest.mock import patch
from app.mobile_settings import store
from app.mobile_settings.server import report
from app.risk.policy import pause
from app.mobile_settings.integration import ensure_gate

def run_demo():
    ensure_gate()
    with TemporaryDirectory() as tmp,patch.dict(os.environ,{'TRADEPILOT_RISK_PAUSED':'false'}):
        path=Path(tmp)/'control.sqlite3'
        with patch.object(store,'SETTINGS_PATH',path):
            ctl=store.ControlStore()
            initial=report(ctl.initialize())
            planned=report(ctl.preferences(1,'automatic',200,90))
            resumed=report(ctl.set_pause(False,planned['settings']['revision'],store.CONFIRM_RESUME))
            paused=report(ctl.set_pause(True))
            path.unlink()
            missing=pause()
            return {'synthetic_demo_only':True,'actual_orders_sent':0,'provider_network_used':False,
                    'initial':initial,'planned':planned,'resumed':resumed,'paused':paused,
                    'missing_state_blocks':missing}

if __name__=='__main__':
    print(json.dumps(run_demo(),indent=2,ensure_ascii=False))
