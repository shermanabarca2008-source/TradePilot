"""Configuración inicial: sin credenciales, órdenes ni acceso a dinero real."""
from typing import Final

APP_VERSION: Final[str] = "0.1.0"
PAPER_INITIAL_CAPITAL_USD: Final[int] = 300
MODE: Final[str] = "paper"
NOTIFICATION_MODES: Final[tuple[str, ...]] = (
    "automatic", "cancellation_window", "manual_confirmation"
)
