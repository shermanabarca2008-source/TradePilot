"""API local de comprobación del entorno; no ejecuta operaciones."""
from app.news.routes import router as news_router
from app.market_data.scanner_routes import router as scanner_router
from fastapi.responses import RedirectResponse
from fastapi import FastAPI
from . import config
from app.market_data.routes import router as market_router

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
app.include_router(market_router)
@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/docs")
app.include_router(scanner_router)
app.include_router(news_router)
