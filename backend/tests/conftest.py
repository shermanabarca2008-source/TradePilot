"""Cada prueba utiliza una cuota y una caché independientes y temporales."""
import pytest
from app.market_data import twelve_data
from app.market_data.request_guard import RequestGuard


@pytest.fixture(autouse=True)
def isolated_market_guard(monkeypatch, tmp_path):
    instance = RequestGuard(tmp_path / 'test_credits.sqlite3', clock=lambda: 100)
    monkeypatch.setattr(twelve_data, 'guard', instance)
    return instance
