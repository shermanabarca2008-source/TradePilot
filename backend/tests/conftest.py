"""Cada prueba utiliza una cuota y una caché independientes y temporales."""
import pytest
from app.market_data import twelve_data
from app.market_data.request_guard import RequestGuard


@pytest.fixture(autouse=True)
def isolated_market_guard(monkeypatch, tmp_path):
    instance = RequestGuard(tmp_path / 'test_credits.sqlite3', clock=lambda: 100)
    monkeypatch.setattr(twelve_data, 'guard', instance)
    return instance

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
