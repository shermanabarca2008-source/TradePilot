"""No declarar un control de pausa efectivo si falta el parche de integración."""
from .store import SettingsError

def ensure_gate():
    from app.risk import policy
    from app.paper_submission import client,service
    if any(getattr(module,'MOBILE_PAUSE_GATE_VERSION',None)!=1 for module in (policy,client,service)):
        raise SettingsError('mobile_pause_gate_not_installed',503)
