from __future__ import annotations

from typing import Optional, Union

from fastapi import APIRouter, Query

from app.api.dependencies import DbSession, get_group_or_404, get_shipments_or_404, get_truck_or_404, parse_ids
from app.core.errors import conflict, unprocessable
from app.models.entities import Truck
from app.schemas.consolidation import TruckMatchOut
from app.schemas.truck import TruckCreate, TruckOut
from app.services import fleet_service
from app.services.serializers import screening_out, truck_out
from app.services.truck_matching_engine import rank_trucks

router = APIRouter(tags=["Trucks"])


@router.get("/trucks", response_model=list[TruckOut], summary="List trucks (simulated fleet)")
def list_trucks(db: DbSession, status: Optional[str] = Query(None, description="Filter by truck status, e.g. 'Available'")):
    q = db.query(Truck).order_by(Truck.id)
    if status:
        q = q.filter(Truck.status == status)
    return [truck_out(t) for t in q.all()]


# NOTE: must be declared before /trucks/{truck_id} so "matches" is not parsed as a truck id.
@router.get("/trucks/matches", response_model=Union[list[TruckMatchOut], dict], summary="Ranked truck candidates for a group or shipments")
def match_trucks(
    db: DbSession,
    group_id: Optional[str] = Query(None, description="Consolidation group id"),
    shipment_ids: Optional[list[str]] = Query(None, description="Shipment ids (repeat or comma separate)"),
    limit: int = Query(10, ge=1, le=50),
    explain: bool = Query(False, description="Return {matches, rejected, screening} including why other trucks were rejected"),
):
    """Order of evaluation: safety screening -> hard constraints (status, capacity, reefer, route, timing)
    -> weighted ranking (route 40 / capacity 25 / time 20 / detour 15, configurable). A score never overrides a
    failed constraint or an unresolved safety result (HTTP 409 SAFETY_BLOCKED / SAFETY_REVIEW_REQUIRED)."""
    ids = parse_ids(shipment_ids)
    if group_id and ids:
        raise unprocessable("INVALID_PARAMETERS", "Provide either group_id or shipment_ids, not both.")
    if group_id:
        g = get_group_or_404(db, group_id)
        if g.status == "Assigned":
            raise conflict("GROUP_ALREADY_ASSIGNED", f"Group {g.id} is already assigned to truck {g.suggested_truck_id}.")
        ids = list(g.shipment_ids or [])
    if not ids:
        raise unprocessable("MISSING_PARAMETER", "Provide group_id or shipment_ids.")
    ships = get_shipments_or_404(db, ids)
    for s in ships:
        if s.status not in ("Available", "Consolidated"):
            raise conflict("SHIPMENT_NOT_AVAILABLE", f"Shipment {s.id} is '{s.status}' and cannot be matched to a truck.")
    res = rank_trucks(db, ships, limit=limit)
    if res["blocked"]:
        sc = res["screening"]
        code = "SAFETY_BLOCKED" if sc.status.value == "BLOCKED" else "SAFETY_REVIEW_REQUIRED"
        raise conflict(code, res["message"], screening_out(sc, group_id or "ADHOC"))
    if explain:
        return {"matches": res["matches"], "rejected": res["rejected"], "screening": screening_out(res["screening"], group_id or "ADHOC")}
    return res["matches"]


@router.get("/trucks/{truck_id}", response_model=TruckOut, summary="Get one truck")
def get_truck(truck_id: str, db: DbSession):
    return truck_out(get_truck_or_404(db, truck_id))


@router.post("/trucks", response_model=TruckOut, status_code=201, summary="Create a (simulated) truck")
def create_truck(body: TruckCreate, db: DbSession):
    t = fleet_service.create_truck_record(db, body)
    db.commit()
    return truck_out(t)
