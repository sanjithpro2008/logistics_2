from __future__ import annotations

import secrets
from typing import Optional

from fastapi import APIRouter, Header, Query

from app.api.dependencies import DbSession, get_truck_or_404
from app.core.config import get_settings
from app.core.errors import APIError, unprocessable
from app.schemas.admin import TruckLocationUpdate, TruckStatusUpdate
from app.services import fleet_service
from app.services.serializers import truck_out
from app.utils.helpers import iso_z, utcnow

router = APIRouter(tags=["Fleet monitoring"])

LOCATION_NOTE = "Positions are simulated city-level unless a tracker posts real GPS pings to /trucks/{id}/location."


def _check_device_key(provided: Optional[str]) -> None:
    key = get_settings().tracker_api_key
    if key and not secrets.compare_digest(provided or "", key):
        raise APIError(401, "INVALID_DEVICE_KEY", "Missing or invalid X-Device-Key header.")


@router.get("/fleet/live", summary="Live fleet: where each truck is, what it is doing and how much room it has")
def live(db: DbSession,
         phase: Optional[str] = Query(None, description="idle | loading | unloading | outbound | returning"),
         has_space: Optional[bool] = Query(None, description="Only trucks that can take another load"),
         empty_run: Optional[bool] = Query(None, description="Only moving trucks with nothing on board")):
    if phase and phase not in fleet_service.PHASES:
        raise unprocessable("INVALID_PHASE", f"phase must be one of {', '.join(fleet_service.PHASES)}.")
    fleet = fleet_service.live_fleet(db)
    rows = [t for t in fleet
            if (not phase or t["phase"] == phase)
            and (has_space is None or t["canTakeMoreLoad"] == has_space)
            and (empty_run is None or t["emptyRun"] == empty_run)]
    return {"asOf": iso_z(utcnow()), "locationNote": LOCATION_NOTE, "summary": fleet_service.fleet_summary(fleet), "trucks": rows}


@router.post("/trucks/{truck_id}/location", summary="Report a GPS position (tracker / driver app)")
def post_location(truck_id: str, body: TruckLocationUpdate, db: DbSession, x_device_key: Optional[str] = Header(None)):
    """If TRACKER_API_KEY is set, the request must carry the same value in the X-Device-Key header."""
    _check_device_key(x_device_key)
    t = fleet_service.update_location(db, truck_id, body.lat, body.lng, body.speed_kmh, body.location_name)
    return {"success": True, "truck": truck_out(t)}


@router.post("/trucks/{truck_id}/status", summary="Update what a truck is doing and how much cargo it carries")
def post_status(truck_id: str, body: TruckStatusUpdate, db: DbSession, x_device_key: Optional[str] = Header(None)):
    _check_device_key(x_device_key)
    t = get_truck_or_404(db, truck_id)
    t = fleet_service.update_status(db, t, body.status.value, body.loaded_weight_kg, body.loaded_volume_m3,
                                    body.destination, body.return_destination, body.trip_status)
    return {"success": True, "truck": truck_out(t)}
