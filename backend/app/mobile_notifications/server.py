"""Servidor móvil de fase 6.1 más bandeja GET. Conserva las restricciones previas."""
import sqlite3
from fastapi import HTTPException
from app.mobile_dashboard.server import create_app as create_dashboard_app
from app.mobile_dashboard.service import DashboardService
from app.paper_submission.model import SubmissionError
from app.paper_proposals.model import ProposalError
from .service import NoticeService

def create_app(dashboard=None,notices=None):
    dashboard=dashboard if dashboard is not None else DashboardService()
    notices=notices if notices is not None else NoticeService(dashboard.path)
    app=create_dashboard_app(dashboard)

    @app.get('/mobile/v1/notices')
    def read_notices():
        try:
            return notices.status()
        except (SubmissionError,ProposalError,sqlite3.Error,OSError,ValueError,
                TypeError,KeyError,AttributeError,ArithmeticError):
            raise HTTPException(503,'mobile_notice_data_unavailable') from None

    return app

app=create_app()
