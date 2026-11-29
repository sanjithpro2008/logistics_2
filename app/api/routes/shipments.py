from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from app.api.dependencies import DbSession
from app.core.errors import conflict, not_found
from app.models.entities import Shipment
from app.schemas.shipment import ShipmentCreate, ShipmentOut
from app.services.serializers import shipment_out, ui_shipment_status
from app.services.shipment_service import cancel_shipment, create_shipment

router = APIRouter(tags=["Shipments"])


@router.get("/shipments", response_model=list[ShipmentOut], summary="List shipments")
def list_shipments(
    db: DbSession,
    status: Optional[str] = Query(None, description="Canonical status (Available, Pending, Consolidated, Assigned, In Transit, Delivered, Cancelled) or UI label (Approved, Safety Review)"),
    category: Optional[str] = None,
    business: Optional[str] = Query(None, description="Case-insensitive business name contains"),
    return_load: Optional[bool] = Query(None, description="Only return-cargo (true) or forward cargo (false)"),
    compatibility: Optional[str] = Query(None, description="Screening status filter, e.g. BLOCKED"),
    include_cancelled: bool = False,
):
    rows = db.query(Shipment).order_by(Shipment.id).all()
    out = []
    for s in rows:
        if s.status == "Cancelled" and not include_cancelled and status != "Cancelled":
            continue
        if status and status not in (s.status, ui_shipment_status(s)):
            continue
        if category and s.category.lower() != category.lower():
            continue
        if business and business.lower() not in s.business_name.lower():
            continue
        if return_load is not None and bool(s.return_load) != return_load:
            continue
        if compatibility and s.compatibility_status != compatibility.upper():
            continue
        out.append(shipment_out(s))
    return out


@router.get("/shipments/{shipment_id}", response_model=ShipmentOut, summary="Get one shipment")
def get_shipment(shipment_id: str, db: DbSession):
    s = db.get(Shipment, shipment_id)
    if not s:
        raise not_found("Shipment", shipment_id)
    return shipment_out(s)


@router.post("/shipments", response_model=ShipmentOut, status_code=201, summary="Create a shipment (screened immediately)")
def post_shipment(body: ShipmentCreate, db: DbSession):
    """The cargo is screened on creation. Unknown / unclassified / inconsistent cargo is held as Pending with
    compatibilityStatus REVIEW_REQUIRED (never auto-approved)."""
    s = create_shipment(db, body.to_fields())
    db.commit()
    return shipment_out(s)


@router.delete("/shipments/{shipment_id}", summary="Cancel a shipment (soft delete)")
def delete_shipment(shipment_id: str, db: DbSession):
    s = db.get(Shipment, shipment_id)
    if not s:
        raise not_found("Shipment", shipment_id)
    if s.status in ("Assigned", "In Transit", "Delivered"):
        raise conflict("SHIPMENT_NOT_CANCELLABLE", f"Shipment {s.id} is '{s.status}' and cannot be cancelled.")
    if s.status == "Cancelled":
        return {"success": True, "id": s.id, "status": "Cancelled", "message": f"Shipment {s.id} was already cancelled."}
    res = cancel_shipment(db, s)
    db.commit()
    return {"success": True, **res, "message": f"Shipment {s.id} cancelled; any open group containing it was released."}
