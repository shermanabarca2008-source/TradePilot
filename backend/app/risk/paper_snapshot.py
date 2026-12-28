"""Cuatro consultas GET a Alpaca Paper mediante el adaptador existente."""
from datetime import datetime, timezone
from app.brokers.alpaca_paper import AlpacaPaperClient


def now():
    return datetime.now(timezone.utc)


class PaperRiskClient(AlpacaPaperClient):
    def account_for_risk(self):
        # El adaptador anterior restringe URL y método. No se modifica su API.
        data = self._get('account')
        keys = ('status', 'currency', 'cash', 'equity', 'last_equity',
                'buying_power', 'long_market_value', 'short_market_value',
                'account_blocked', 'trading_blocked', 'trade_suspended_by_user',
                'pending_transfer_in', 'pending_transfer_out')
        return {key: data.get(key) for key in keys}


def collect():
    start = now()
    client = PaperRiskClient()
    account = client.account_for_risk()
    positions = client.positions()
    orders = client.orders(status='open', limit=50)
    clock = client.clock()
    return {'started_at': start, 'finished_at': now(), 'account': account,
            'positions': positions, 'orders': orders, 'clock': clock}
