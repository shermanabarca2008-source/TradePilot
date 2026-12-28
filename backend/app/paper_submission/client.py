"""Un único POST permitido al host Paper; GET para cuenta, posición y conciliación."""
from hashlib import sha256
from uuid import UUID
import os
import httpx
from app.paper_preflight.client import PaperReadClient, ReadError
from app.paper_submission.model import SubmissionError, validate_payload, require
from app.paper_proposals.model import ASSETS
from app.risk.policy import (number, up, CAPITAL_CAP, EXPOSURE_FRACTION,
                             POSITION_FRACTION, DAILY_LOSS_FRACTION,EQUITY_FLOOR)
from app.paper_preflight.checks import FEE
from app.risk.policy import pause

MOBILE_PAUSE_GATE_VERSION=1

class BeforeSendPaused(SubmissionError):
    """El adaptador aún no intentó ninguna solicitud al bróker."""

PAPER_URL='https://paper-api.alpaca.markets/v2'

def enabled():
    return os.getenv('TRADEPILOT_PAPER_SUBMISSION_ENABLED','false').strip().lower()=='true'

def fingerprint(account):
    try:
        value=str(UUID(account['id']))
        require(account['currency']=='USD','account_currency_unverified')
        return sha256(('alpaca-paper-account-v1:'+value).encode()).hexdigest()
    except SubmissionError:
        raise
    except (ValueError,KeyError,TypeError,AttributeError):
        raise SubmissionError('paper_account_identity_unverified') from None

def validate_account(account,order):
    """Última comprobación adicional; el preflight ya evalúa la cartera completa."""
    try:
        require(account['status']=='ACTIVE' and account['currency']=='USD'
                and account['account_blocked'] is False and account['trading_blocked'] is False
                and (account.get('trade_suspended_by_user') is False or account.get('trade_suspended_by_user') is None)
                and all(account.get(k) is None or number(account[k])==0 for k in
                        ('pending_transfer_in','pending_transfer_out')),'paper_account_blocked')
        cash,equity,bp,last,long_value,short_value=(number(account[k]) for k in
                ('cash','equity','buying_power','last_equity','long_market_value','short_market_value'))
        require(cash>=0 and bp>=0 and short_value==0 and long_value>=0
                and equity>EQUITY_FLOOR and last>0
                and (equity-last)/last>-DAILY_LOSS_FRACTION,'paper_account_risk_changed')
        require(abs(cash+long_value+short_value-equity)<=max(number('0.50'),equity*number('0.005')),
                'paper_account_values_inconsistent')
        if order['side']=='buy':
            base=min(equity,CAPITAL_CAP)
            cost=up(number(order['qty'])*number(order['limit_price'])*(1+FEE))
            require(cost<=min(cash,bp,base*POSITION_FRACTION,base*EXPOSURE_FRACTION-long_value),
                    'paper_account_budget_changed')
    except SubmissionError:
        raise
    except (ValueError,KeyError,TypeError,ArithmeticError):
        raise SubmissionError('paper_account_data_invalid') from None

def validate_sell_position(raw,order):
    try:
        qty=number(order['qty'])
        require(raw['symbol']==order['symbol'] and raw['asset_class']=='us_equity'
                and raw['side']=='long' and number(raw['qty'])==qty
                and qty<=number(raw['qty_available'])<=number(raw['qty']),
                'sell_quantity_not_available')
    except SubmissionError:
        raise
    except (ValueError,KeyError,TypeError,ArithmeticError):
        raise SubmissionError('sell_position_unverified') from None

class PaperSubmissionClient(PaperReadClient):
    def account_raw(self):
        return self._get(PAPER_URL+'/account')

    def position_raw(self,symbol):
        if symbol not in ASSETS:
            raise SubmissionError('unsupported_asset')
        return self._get(PAPER_URL+'/positions/'+symbol)

    def submit_once(self,order):
        """No hay retry. Cualquier respuesta no confirmable se considera incierta."""
        if not enabled():
            raise SubmissionError('paper_submission_disabled')
        validate_payload(order)
        if pause():
            raise BeforeSendPaused('mobile_pause_before_post')
        try:
            res=httpx.post(PAPER_URL+'/orders',json=order,
                headers={'APCA-API-KEY-ID':self._key,'APCA-API-SECRET-KEY':self._secret,
                         'Accept':'application/json'},timeout=8.0,
                follow_redirects=False,trust_env=False)
            if not 200<=res.status_code<300:
                raise SubmissionError('broker_http_'+str(res.status_code)+'_submission_uncertain')
            raw=res.json()
            if not isinstance(raw,dict):
                raise SubmissionError('broker_response_uncertain')
            return raw
        except (httpx.RequestError,ValueError):
            raise SubmissionError('broker_transport_or_response_uncertain') from None
