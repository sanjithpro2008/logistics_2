from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from app.api.dependencies import DbSession
from app.schemas.requests import OWNER_TOKEN_MAX, OWNER_TOKEN_MIN, ShipmentRequestCreate, TruckRequestCreate
from app.services import public_service, request_service

router = APIRouter(prefix="/public", tags=["Public portal (no admin key)"])

_OWNER_DOC = "Random id the browser keeps; identifies 'my' requests"


@router.get("/trucks", summary="Registered trucks + which ones are available (live map data). Your own trucks are always included.")
def trucks(db: DbSession, owner: Optional[str] = Query(None, min_length=OWNER_TOKEN_MIN, max_length=OWNER_TOKEN_MAX)):
    return public_service.public_fleet(db, owner)


@router.get("/availability", summary="Which available trucks could carry my goods from A (to B)? (no driver details)")
def availability(db: DbSession,
                 from_city: str = Query(..., alias="from", description="Pickup city"),
                 to_city: Optional[str] = Query(None, alias="to", description="Drop city (optional)"),
                 weight_kg: Optional[float] = Query(None, alias="weightKg", gt=0),
                 volume_m3: Optional[float] = Query(None, alias="volumeM3", gt=0)):
    return public_service.public_search(db, from_city, to_city, weight_kg, volume_m3)


@router.post("/requests/shipment", status_code=201, summary="Ask for a truck for my shipment (an admin decides)")
def request_shipment(body: ShipmentRequestCreate, db: DbSession):
    r = request_service.create_shipment_request(db, body)
    return {"success": True, "request": request_service.request_out(r),
            "message": f"Request {r.id} sent. An admin will accept it, offer a better-fitting truck, or reject it."}


@router.post("/requests/truck", status_code=201, summary="Ask to register my vehicle (an admin decides)")
def request_truck(body: TruckRequestCreate, db: DbSession):
    r = request_service.create_truck_request(db, body)
    return {"success": True, "request": request_service.request_out(r),
            "message": f"Registration {r.id} sent. Your vehicle appears on the map as 'awaiting approval' until an admin approves it."}


@router.get("/requests", summary="My requests and what the admin decided")
def my_requests(db: DbSession, owner: str = Query(..., min_length=OWNER_TOKEN_MIN, max_length=OWNER_TOKEN_MAX, description=_OWNER_DOC)):
    return {"requests": request_service.list_for_owner(db, owner)}


@router.post("/requests/{request_id}/cancel", summary="Cancel one of my requests (only while it is still pending)")
def cancel_my_request(request_id: str, db: DbSession,
                      owner: str = Query(..., min_length=OWNER_TOKEN_MIN, max_length=OWNER_TOKEN_MAX, description=_OWNER_DOC)):
    r = request_service.cancel_request(db, request_id, owner)
    return {"success": True, "request": request_service.request_out(r), "message": f"Request {r.id} cancelled."}
