"""API local de comprobación del entorno; no ejecuta operaciones."""
from app.paper_performance.routes import router as performance_router
from app.paper_tracking.routes import router as tracking_router
from app.paper_preflight.routes import router as preflight_router
from app.paper_proposals.routes import router as proposals_router
from app.shadow.routes import router as shadow_router
from app.backtest.routes import router as backtest_router
from app.risk.routes import router as risk_router
from app.strategies.routes import router as strategy_router
from app.indicators.routes import router as indicators_router
from app.brokers.routes import router as paper_router
from app.news.routes import router as news_router
from app.market_data.scanner_routes import router as scanner_router
from fastapi.responses import RedirectResponse
from fastapi import FastAPI
from . import config
from app.market_data.routes import router as market_router
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi.openapi.docs import (
    get_swagger_ui_html,
    get_redoc_html
)

app = FastAPI(
    title="TradePilot",
    version=config.APP_VERSION,
    docs_url=None,
    redoc_url=None
)

BASE_DIR = Path(__file__).resolve().parents[1]

app.mount(
    "/static",
    StaticFiles(directory=BASE_DIR / "static"),
    name="static"
)


@app.get("/docs", include_in_schema=False)
def swagger_documentation():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title="TradePilot - Swagger UI",
        swagger_js_url="/static/swagger-ui-bundle.js",
        swagger_css_url="/static/swagger-ui.css"
    )


@app.get("/redoc", include_in_schema=False)
def redoc_documentation():
    return get_redoc_html(
        openapi_url=app.openapi_url,
        title="TradePilot - ReDoc",
        redoc_js_url="/static/redoc.standalone.js",
        with_google_fonts=False
    )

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
app.include_router(paper_router)
app.include_router(indicators_router)
app.include_router(strategy_router)
app.include_router(risk_router)
app.include_router(backtest_router)
app.include_router(shadow_router)
app.include_router(proposals_router)
app.include_router(preflight_router)
app.include_router(tracking_router)
app.include_router(performance_router)