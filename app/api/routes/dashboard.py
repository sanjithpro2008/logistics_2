from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import text

from app.api.dependencies import DbSession
from app.core.config import get_settings
from app.database.database import engine
from app.models.entities import ConsolidationGroup, Shipment, Truck
from app.schemas.analytics import DashboardOut
from app.services import analytics_engine
from app.streaming.condense_adapter import get_adapter
from app.utils.helpers import iso_z, utcnow

router = APIRouter(tags=["Dashboard & Health"])


@router.get("/dashboard", response_model=DashboardOut, summary="Dashboard metrics and lists (computed from stored data)")
def get_dashboard(db: DbSession):
    return analytics_engine.dashboard(db)


@router.get("/health", summary="Backend status")
def health(db: DbSession):
    cfg = get_settings()
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:  # pragma: no cover
        db_ok = False
    adapter = get_adapter()
    return {
        "status": "ok" if db_ok else "degraded",
        "service": cfg.app_name,
        "time": iso_z(utcnow()),
        "database": {"ok": db_ok, "type": engine.dialect.name, "host": engine.url.host or "local file"},
        "data": {"trucks": db.query(Truck).count(), "shipments": db.query(Shipment).count(), "groups": db.query(ConsolidationGroup).count()},
        "streaming": adapter.status(),
        "dataNote": "Simulated prototype data; estimated costs and distances.",
    }
