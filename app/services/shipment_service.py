"""Shipment lifecycle helpers: screening on creation, safe cancellation, group invalidation."""
from __future__ import annotations

from typing import Iterable

from app.core.constants import ScreeningStatus as S
from app.models.entities import ConsolidationGroup, ReturnMatch, Shipment
from app.services.safety_engine import screen
from app.streaming import event_producer as ev
from app.utils.helpers import iso_z, next_id

OPEN_GROUP_STATUSES = ("Recommended", "Held", "Blocked")


def finalize_screening(s: Shipment) -> None:
    """Screen a single shipment and set compatibility/status. Unknown/unresolved => Pending (held)."""
    sc = screen([s])
    s.compatibility_status = sc.status.value
    s.compatibility_notes = sc.reasons
    if s.status in ("Available", "Pending"):
        s.status = "Available" if sc.status in (S.APPROVED_FOR_REVIEW, S.CONDITIONAL) else "Pending"


def next_shipment_id(db) -> str:
    return next_id("SHP-", [r[0] for r in db.query(Shipment.id).all()], width=4, start=1001)


def create_shipment(db, fields: dict) -> Shipment:
    s = Shipment(id=next_shipment_id(db), status="Available", **fields)
    finalize_screening(s)
    db.add(s)
    db.flush()
    sc = screen([s])
    ev.publish(db, ev.SHIPMENT_CREATED, {"shipmentId": s.id, "businessName": s.business_name, "status": s.status})
    ev.publish(db, ev.SAFETY_SCREENING_COMPLETED, {"shipmentId": s.id, "status": sc.status.value, "reasons": sc.reasons})
    return s


def release_groups_containing(db, shipment_ids: Iterable[str]) -> list:
    """Delete OPEN (not yet assigned) groups that include any of these shipments; free their members."""
    ids = set(shipment_ids)
    removed = []
    for g in db.query(ConsolidationGroup).filter(ConsolidationGroup.status.in_(OPEN_GROUP_STATUSES)).all():
        if ids & set(g.shipment_ids or []):
            for sid in g.shipment_ids or []:
                m = db.get(Shipment, sid)
                if m and m.status == "Consolidated":
                    m.status, m.group_id = "Available", None
            removed.append(g.id)
            db.delete(g)
    return removed


def cancel_shipment(db, s: Shipment) -> dict:
    release_groups_containing(db, [s.id])
    for m in db.query(ReturnMatch).filter(ReturnMatch.shipment_id == s.id).all():
        db.delete(m)
    s.status, s.group_id = "Cancelled", None
    ev.publish(db, ev.SHIPMENT_UPDATED, {"shipmentId": s.id, "status": "Cancelled"})
    return {"id": s.id, "status": "Cancelled", "cancelledAt": iso_z(None)}
