"""Cuenta y curva histórica de Paper, sin métodos de escritura."""
from app.paper_preflight.client import PaperReadClient,PAPER
from .history import HISTORY_PARAMS

class PerformanceReadClient(PaperReadClient):
    def account_raw(self):
        return self._get(PAPER+'/account')

    def portfolio_history(self):
        return self._get(PAPER+'/account/portfolio/history',dict(HISTORY_PARAMS))
