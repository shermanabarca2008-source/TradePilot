"""API local de comprobación del entorno; no ejecuta operaciones."""
from fastapi import FastAPI
from . import config

app = FastAPI(title="TradePilot", version=config.APP_VERSION)


@app.get("/health")
def health() -> dict:
    """Comprueba que el servidor responde, no la salud de proveedores externos."""
    return {"status": "ok", "version": config.APP_VERSION}


@app.get("/config")
def get_config() -> dict:
    """Expone requisitos iniciales sin claves ni acceso a cuentas reales."""
    return {
        "mode": config.MODE,
        "initial_virtual_capital_usd": config.PAPER_INITIAL_CAPITAL_USD,
        "asset_selection": "dynamic",
        "risk_profile": "moderate",
        "notification_modes_planned": list(config.NOTIFICATION_MODES),
        "order_execution_enabled": False,
        "live_trading_enabled": False,
        "market_data_connected": False,
    }
