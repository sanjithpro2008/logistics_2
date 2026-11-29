from __future__ import annotations

from fastapi import APIRouter

from app.api.dependencies import DbSession
from app.schemas.analytics import AnalyticsOut
from app.services import analytics_engine

router = APIRouter(prefix="/analytics", tags=["Analytics"])


@router.get("", response_model=AnalyticsOut, summary="Overall analytics (computed from stored data)")
def overall(db: DbSession):
    return analytics_engine.analytics(db)


@router.get("/costs", summary="Cost analytics: individual vs consolidated, savings per group")
def costs(db: DbSession):
    return analytics_engine.cost_analytics(db)


@router.get("/utilization", summary="Truck capacity utilisation and empty-return opportunities")
def utilization(db: DbSession):
    return analytics_engine.utilization_analytics(db)


@router.get("/safety", summary="Safety screening counts: holds, conditional, blocked")
def safety(db: DbSession):
    return analytics_engine.safety_analytics(db)
