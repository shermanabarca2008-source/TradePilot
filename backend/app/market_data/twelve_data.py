import hashlib
import os
from pathlib import Path
import re
import sqlite3

import httpx
from dotenv import load_dotenv

from app.market_data.request_guard import RequestGuard, QuotaExceeded

BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR / '.env')

# Una instancia compartida por todas las peticiones de este proceso.
guard = RequestGuard(BACKEND_DIR / 'data' / 'twelve_data_credits.sqlite3')


class MarketDataError(Exception):
    def __init__(self, message, code=502):
        super().__init__(message)
        self.code = code


def get_local_usage():
    try:
        return guard.stats()
    except (sqlite3.Error, OSError):
        raise MarketDataError('Registro local de créditos no disponible.', 503) from None


class TwelveDataClient:
    BASE_URL = 'https://api.twelvedata.com'

    def __init__(self):
        self.api_key = os.getenv('TWELVEDATA_API_KEY', '').strip()
        if not self.api_key:
            raise MarketDataError('API Key de Twelve Data no configurada.', 503)
        # Distinguir cambios de cuenta sin guardar la clave en la caché.
        self._namespace = hashlib.sha256(self.api_key.encode()).hexdigest()

    @staticmethod
    def _symbol(symbol):
        if not isinstance(symbol, str) or not re.fullmatch(r'[A-Za-z0-9./:_-]{1,30}', symbol):
            raise MarketDataError('Símbolo no válido: se admite uno por consulta.', 400)
        return symbol.upper()

    def _cached(self, key, ttl, fetch):
        try:
            return guard.run((self._namespace, *key), ttl, fetch)
        except QuotaExceeded as error:
            raise MarketDataError(str(error), 429) from None
        except (sqlite3.Error, OSError):
            raise MarketDataError('Registro local de créditos no disponible.', 503) from None

    def _request(self, endpoint, params):
        headers = {'Authorization': f'apikey {self.api_key}'}
        try:
            response = httpx.get(f'{self.BASE_URL}/{endpoint}', headers=headers,
                                 params=params, timeout=20)
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            raise MarketDataError(f'Twelve Data rechazó la consulta ({code}).',
                                  429 if code == 429 else 502) from None
        except httpx.TimeoutException:
            raise MarketDataError('Tiempo de espera agotado.', 504) from None
        except httpx.RequestError:
            raise MarketDataError('No se pudo conectar con Twelve Data.', 503) from None
        except ValueError:
            raise MarketDataError('Respuesta no válida del proveedor.') from None
        if not isinstance(data, dict):
            raise MarketDataError('Formato de respuesta inesperado.')
        if data.get('status') == 'error':
            raise MarketDataError('El proveedor rechazó la consulta.',
                                  429 if str(data.get('code')) == '429' else 502)
        return data

    def get_price(self, symbol):
        symbol = self._symbol(symbol)
        def fetch():
            data = self._request('price', {'symbol': symbol})
            if 'price' not in data:
                raise MarketDataError('Precio no disponible.')
            return {'symbol': symbol, 'price': data['price'], 'provider': 'Twelve Data'}
        return self._cached(('price', symbol), 60, fetch)

    def get_history(self, symbol, interval='1day', outputsize=100):
        symbol = self._symbol(symbol)
        ttl = {'1day': 900, '1week': 3600, '1month': 3600}.get(interval, 60)
        def fetch():
            data = self._request('time_series', {
                'symbol': symbol, 'interval': interval,
                'outputsize': outputsize, 'order': 'asc',
            })
            if not isinstance(data.get('values'), list):
                raise MarketDataError('Historial no disponible.')
            return data
        return self._cached(('history', symbol, interval, outputsize), ttl, fetch)

    def get_usage(self):
        return self._cached(('usage',), 60, lambda: self._request('api_usage', {}))
