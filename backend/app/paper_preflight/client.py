"""Lectura con hosts fijos; sin POST, redirecciones ni credenciales en respuestas."""
import os
import re
import httpx
from app.paper_proposals.model import ASSETS

PAPER='https://paper-api.alpaca.markets/v2'
DATA='https://data.alpaca.markets/v2'
FEED='iex'


class ReadError(Exception):
    def __init__(self,reason,status=None):
        super().__init__(reason)
        self.reason,self.status=reason,status


class PaperReadClient:
    def __init__(self):
        self._key=os.getenv('ALPACA_PAPER_KEY_ID','').strip()
        self._secret=os.getenv('ALPACA_PAPER_SECRET_KEY','').strip()
        if not self._key or not self._secret:
            raise ReadError('paper_credentials_missing')

    def _get(self,url,params=None,not_found=False):
        try:
            response=httpx.get(url,params=params,headers={
                'APCA-API-KEY-ID':self._key,'APCA-API-SECRET-KEY':self._secret,
                'Accept':'application/json'},timeout=8.0,follow_redirects=False,trust_env=False)
            if not_found and response.status_code==404:
                return None
            response.raise_for_status()
            obj=response.json()
        except httpx.HTTPStatusError as exc:
            raise ReadError('alpaca_read_rejected',exc.response.status_code) from None
        except httpx.TimeoutException:
            raise ReadError('alpaca_read_timeout') from None
        except (httpx.RequestError,ValueError):
            raise ReadError('alpaca_read_unavailable_or_invalid') from None
        if not isinstance(obj,dict):
            raise ReadError('alpaca_read_invalid_response')
        return obj

    @staticmethod
    def _symbol(symbol):
        if symbol not in ASSETS:
            raise ReadError('unsupported_asset')
        return symbol

    def asset(self,symbol):
        return self._get(f'{PAPER}/assets/{self._symbol(symbol)}')

    def quote(self,symbol):
        return self._get(f'{DATA}/stocks/{self._symbol(symbol)}/quotes/latest',
                         {'feed':FEED,'currency':'USD'})

    def order_lookup(self,client_id):
        if not isinstance(client_id,str) or not re.fullmatch(r'tp-p-[0-9a-f]{40}',client_id):
            raise ReadError('invalid_reconciliation_id')
        return self._get(f'{PAPER}/orders:by_client_order_id',{'client_order_id':client_id},not_found=True)
