from __future__ import annotations

from typing import Optional

from fastapi import APIRouter

from app.api.dependencies import DbSession, get_group_or_404, get_shipments_or_404
from app.models.entities import ConsolidationGroup, Shipment
from app.schemas.safety import SafetyCheckRequest, SafetyScreeningOut
from app.services.safety_engine import screen
from app.services.serializers import screening_out
from app.streaming import event_producer as ev

router = APIRouter(prefix="/safety", tags=["Safety screening"])


def _screen_group(db, gid: str, ship_ids: list) -> dict:
    ships = [db.get(Shipment, i) for i in ship_ids]
    ships = [s for s in ships if s]
    sc = screen(ships)
    ev.publish(db, ev.SAFETY_SCREENING_COMPLETED, {"groupId": gid, "shipmentIds": [s.id for s in ships], "status": sc.status.value})
    return screening_out(sc, gid)


@router.post("/check", response_model=list[SafetyScreeningOut], summary="Screen shipments / a group for cargo compatibility")
def check(db: DbSession, body: Optional[SafetyCheckRequest] = None):
    """PRELIMINARY prototype screening, not dangerous-goods certification. Returns one result per screened group.

    * `group_id` -> screens that group's current shipments
    * `shipment_ids` -> screens those shipments together as one group (groupId = "ADHOC")
    * neither -> screens every stored consolidation group

    status is the most restrictive finding: BLOCKED > REVIEW_REQUIRED > CONDITIONAL > APPROVED_FOR_REVIEW."""
    body = body or SafetyCheckRequest()
    out: list = []
    if body.group_id:
        g = get_group_or_404(db, body.group_id)
        out.append(_screen_group(db, g.id, list(g.shipment_ids or [])))
    elif body.shipment_ids:
        ships = get_shipments_or_404(db, body.shipment_ids)
        out.append(_screen_group(db, "ADHOC", [s.id for s in ships]))
    else:
        order = {"Recommended": 0, "Assigned": 1, "Held": 2, "Blocked": 3}
        for g in sorted(db.query(ConsolidationGroup).all(), key=lambda g: (order.get(g.status, 9), g.id)):
            out.append(_screen_group(db, g.id, list(g.shipment_ids or [])))
    db.commit()
    return out
