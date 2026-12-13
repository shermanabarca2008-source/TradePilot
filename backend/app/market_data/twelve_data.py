
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv


# Ubicacion del directorio backend.
BACKEND_DIR = Path(__file__).resolve().parents[2]

# Cargar las variables de entorno.
load_dotenv(BACKEND_DIR / ".env")


class MarketDataError(Exception):
    """Error controlado del proveedor financiero."""

    def __init__(self, message, code=502):
        super().__init__(message)
        self.code = code


class TwelveDataClient:

    BASE_URL = "https://api.twelvedata.com"

    def __init__(self):
        self.api_key = os.getenv(
            "TWELVEDATA_API_KEY", ""
        ).strip()

        if not self.api_key:
            raise MarketDataError(
                "API Key de Twelve Data no configurada.",
                503
            )

    def _request(self, endpoint, params):

        headers = {
            "Authorization": f"apikey {self.api_key}"
        }

        try:
            response = httpx.get(
                f"{self.BASE_URL}/{endpoint}",
                headers=headers,
                params=params,
                timeout=20
            )

            response.raise_for_status()
            data = response.json()

        except httpx.HTTPStatusError as error:
            code = error.response.status_code

            raise MarketDataError(
                f"Twelve Data rechazo la consulta ({code}).",
                429 if code == 429 else 502
            ) from None

        except httpx.TimeoutException:
            raise MarketDataError(
                "Tiempo de espera agotado.",
                504
            ) from None

        except httpx.RequestError:
            raise MarketDataError(
                "No se pudo conectar con Twelve Data.",
                503
            ) from None

        except ValueError:
            raise MarketDataError(
                "Respuesta no valida del proveedor."
            ) from None

        if not isinstance(data, dict):
            raise MarketDataError(
                "Formato de respuesta inesperado."
            )

        if data.get("status") == "error":
            code = data.get("code")

            raise MarketDataError(
                "El proveedor rechazo la consulta.",
                429 if str(code) == "429" else 502
            )

        return data

    def get_price(self, symbol):

        data = self._request(
            "price",
            {"symbol": symbol.upper()}
        )

        if "price" not in data:
            raise MarketDataError(
                "Precio no disponible."
            )

        return {
            "symbol": symbol.upper(),
            "price": data["price"],
            "provider": "Twelve Data"
        }

    def get_history(
        self,
        symbol,
        interval="1day",
        outputsize=100
    ):

        data = self._request(
            "time_series",
            {
                "symbol": symbol.upper(),
                "interval": interval,
                "outputsize": outputsize,
                "order": "asc"
            }
        )

        if not isinstance(data.get("values"), list):
            raise MarketDataError(
                "Historial no disponible."
            )

        return data

    def get_usage(self):
        return self._request("api_usage", {})
