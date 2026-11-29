from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from app.api.dependencies import DbSession
from app.models.entities import ReturnMatch
from app.schemas.assignment import AssignmentCreate, ReturnAssignRequest, ReturnLoadOut, ReturnSearchRequest  # noqa: F401
from app.services.assignment_service import assign_return_load
from app.services.return_matching_engine import find_return_loads
from app.services.serializers import assignment_out, return_out

router = APIRouter(prefix="/return-loads", tags=["Return loads"])


@router.post("/search", response_model=list[ReturnLoadOut], summary="Search return-trip (backhaul) loads")
def search(db: DbSession, body: Optional[ReturnSearchRequest] = None):
    """Only trucks genuinely on a trip (In Transit / Unloading / Returning) have a return opportunity; Available or Loading
    trucks are never assumed to be returning. Capacity already committed on the return leg is respected and cargo is screened
    with the SAME safety rules as forward cargo (together with cargo already booked on that truck's return leg).
    With a truck_id that is not return-eligible the response is 409 TRUCK_NOT_RETURN_ELIGIBLE."""
    body = body or ReturnSearchRequest()
    return [return_out(m) for m in find_return_loads(db, truck_id=body.truck_id)]


@router.get("", response_model=list[ReturnLoadOut], summary="Stored return-load matches from the last searches")
def list_matches(db: DbSession, truck_id: Optional[str] = None, status: Optional[str] = Query(None, description="Suggested | Assigned")):
    q = db.query(ReturnMatch).order_by(ReturnMatch.score.desc(), ReturnMatch.id)
    if truck_id:
        q = q.filter(ReturnMatch.truck_id == truck_id)
    if status:
        q = q.filter(ReturnMatch.status == status)
    return [return_out({**(r.payload or {}), "id": r.id, "matchStatus": r.status}) for r in q.all()]


@router.post("/assign", status_code=201, summary="Book a return load onto a truck's return leg")
def assign(body: ReturnAssignRequest, db: DbSession):
    a, m = assign_return_load(db, body.truck_id, body.shipment_id)
    return {"success": True, "assignmentId": a.id, "truckId": a.truck_id, "shipmentId": body.shipment_id,
            "message": f"Return load {body.shipment_id} booked on truck {a.truck_id}.", "assignment": {**assignment_out(a), "match": m}}
