"""Sin adaptador de escritura: cuenta identificada y orden por client_order_id."""
from app.paper_preflight.client import PaperReadClient,PAPER
from app.paper_submission.client import fingerprint

class TrackingReadClient(PaperReadClient):
    def account_fingerprint(self):
        return fingerprint(self._get(PAPER+'/account'))
