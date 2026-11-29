from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from app.api.dependencies import DbSession, get_group_or_404
from app.models.entities import ConsolidationGroup, Meta, Shipment
from app.schemas.consolidation import ConsolidationGroupOut, ConsolidationRunRequest
from app.services.consolidation_engine import run_consolidation
from app.services.serializers import group_out, shipment_out

router = APIRouter(prefix="/consolidation", tags=["Consolidation"])

_RANK = {"Recommended": 0, "Assigned": 1, "Held": 2, "Blocked": 3}


def _sorted(groups: list) -> list:
    return sorted(groups, key=lambda g: (_RANK.get(g.status, 9), -g.savings, g.id))


@router.post("/run", response_model=list[ConsolidationGroupOut], summary="Run the consolidation heuristic")
def run(db: DbSession, body: Optional[ConsolidationRunRequest] = None):
    """Replaces previous OPEN recommendations. Returns Recommended groups plus Held (REVIEW_REQUIRED) and Blocked
    examples so the safety gate is visible; Held/Blocked groups are never assignable."""
    body = body or ConsolidationRunRequest()
    rows = run_consolidation(db, max_group_size=body.max_group_size, shipment_ids=body.shipment_ids, include_held=body.include_held)
    return [group_out(g) for g in _sorted(rows)]


@router.get("/groups", response_model=list[ConsolidationGroupOut], summary="List consolidation groups")
def list_groups(db: DbSession, status: Optional[str] = Query(None, description="Recommended | Held | Blocked | Assigned")):
    q = db.query(ConsolidationGroup)
    if status:
        q = q.filter(ConsolidationGroup.status == status)
    return [group_out(g) for g in _sorted(q.all())]


@router.get("/summary", summary="Statistics of the last consolidation run")
def summary(db: DbSession):
    m = db.get(Meta, "last_consolidation_run")
    return m.value if m else {"message": "Consolidation has not been run yet."}


@router.get("/groups/{group_id}", summary="One group with its shipments, screening and reasoning")
def get_group(group_id: str, db: DbSession):
    g = get_group_or_404(db, group_id)
    members = [db.get(Shipment, i) for i in g.shipment_ids or []]
    return {**group_out(g), "shipments": [shipment_out(s) for s in members if s], "screening": g.screening}
