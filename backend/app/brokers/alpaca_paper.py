"""Cliente exclusivamente de lectura para Alpaca Paper Trading."""
import os
from datetime import datetime, timezone
from pathlib import Path
from decimal import Decimal, InvalidOperation

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / '.env')

PAPER_BASE_URL = 'https://paper-api.alpaca.markets/v2'
INITIAL_TARGET = Decimal('300')


class PaperBrokerError(Exception):
    def __init__(self, message, code=502):
        super().__init__(message)
        self.code = code


def _project(data, fields):
    return {field: data.get(field) for field in fields}


def _money(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError
        return number
    except (InvalidOperation, ValueError, TypeError):
        raise PaperBrokerError('Importe invalido recibido de Alpaca.') from None


class AlpacaPaperClient:
    """No admite URL configurable, redirecciones ni metodos de escritura."""

    def __init__(self):
        self._key = os.getenv('ALPACA_PAPER_KEY_ID', '').strip()
        self._secret = os.getenv('ALPACA_PAPER_SECRET_KEY', '').strip()
        if not self._key or not self._secret:
            raise PaperBrokerError('Credenciales Paper de Alpaca no configuradas.', 503)

    def _get(self, endpoint, params=None, *, expected=dict):
        if endpoint not in {'account', 'positions', 'orders', 'clock'}:
            raise PaperBrokerError('Ruta no autorizada.', 400)
        try:
            response = httpx.get(
                f'{PAPER_BASE_URL}/{endpoint}',
                headers={'APCA-API-KEY-ID': self._key,
                         'APCA-API-SECRET-KEY': self._secret,
                         'Accept': 'application/json'},
                params=params,
                timeout=15.0,
                follow_redirects=False,
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            message = {401: 'Alpaca rechazo las credenciales Paper (401).',
                       403: 'Alpaca denego el acceso (403).',
                       429: 'Limite de consultas de Alpaca alcanzado (429).'}
            raise PaperBrokerError(message.get(status, f'Alpaca rechazo la consulta ({status}).'), 429 if status == 429 else 502) from None
        except httpx.TimeoutException:
            raise PaperBrokerError('Tiempo de espera agotado en Alpaca.', 504) from None
        except httpx.RequestError:
            raise PaperBrokerError('No se pudo conectar con Alpaca.', 503) from None
        except ValueError:
            raise PaperBrokerError('Respuesta JSON invalida de Alpaca.') from None
        if not isinstance(data, expected) or (isinstance(data, list) and any(not isinstance(item, dict) for item in data)):
            raise PaperBrokerError('Formato inesperado de Alpaca.')
        return data

    @staticmethod
    def _envelope(**fields):
        return {'provider': 'Alpaca', 'mode': 'paper', 'read_only': True,
                'order_execution_enabled': False, 'live_trading_enabled': False,
                'fetched_at': datetime.now(timezone.utc).isoformat(), **fields}

    def account(self):
        data = self._get('account')
        if data.get('currency') != 'USD' or not isinstance(data.get('status'), str):
            raise PaperBrokerError('Cuenta inesperada o moneda distinta de USD.')
        cash, equity = _money(data.get('cash')), _money(data.get('equity'))
        return self._envelope(
            status=data['status'], currency='USD', cash=str(cash), equity=str(equity),
            buying_power=str(_money(data['buying_power'])) if data.get('buying_power') is not None else None,
            account_blocked=data.get('account_blocked'), trading_blocked=data.get('trading_blocked'),
            initial_virtual_capital_target_usd=str(INITIAL_TARGET),
            cash_matches_initial_target=cash == INITIAL_TARGET,
            equity_matches_initial_target=equity == INITIAL_TARGET,
            initial_balance_verified=False,
        )

    def positions(self):
        data = self._get('positions', expected=list)
        fields = ('symbol', 'asset_class', 'qty', 'side', 'avg_entry_price', 'market_value', 'cost_basis', 'current_price', 'unrealized_pl', 'unrealized_plpc')
        return self._envelope(count=len(data), positions=[_project(item, fields) for item in data])

    def orders(self, status='all', limit=50):
        if status not in {'open', 'closed', 'all'} or type(limit) is not int or not 1 <= limit <= 50:
            raise PaperBrokerError('Parametros de ordenes invalidos.', 400)
        data = self._get('orders', {'status': status, 'limit': limit, 'direction': 'desc', 'nested': 'false'}, expected=list)
        fields = ('id', 'symbol', 'asset_class', 'side', 'type', 'status', 'qty', 'notional', 'filled_qty', 'filled_avg_price', 'submitted_at', 'filled_at', 'canceled_at', 'limit_price', 'stop_price')
        return self._envelope(count=len(data), status_filter=status, limit=limit, orders=[_project(item, fields) for item in data])

    def clock(self):
        data = self._get('clock')
        if type(data.get('is_open')) is not bool or not all(isinstance(data.get(k), str) for k in ('timestamp', 'next_open', 'next_close')):
            raise PaperBrokerError('Reloj de mercado inesperado.')
        return self._envelope(market='US equities regular session', **_project(data, ('timestamp', 'is_open', 'next_open', 'next_close')))
