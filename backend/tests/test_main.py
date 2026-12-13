"""Pruebas de humo y de los límites de esta primera versión."""
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}


def test_paper_config():
    data = client.get("/config").json()
    assert data["mode"] == "paper"
    assert data["initial_virtual_capital_usd"] == 300
    assert data["asset_selection"] == "dynamic"
    assert data["risk_profile"] == "moderate"
    assert len(data["notification_modes_planned"]) == 3
    assert data["order_execution_enabled"] is False
    assert data["live_trading_enabled"] is False
    assert data["market_data_connected"] is False


def test_no_execution_endpoint():
    assert client.post("/orders", json={"symbol": "TEST"}).status_code == 404
    assert client.post("/config", json={"live_trading_enabled": True}).status_code == 405
