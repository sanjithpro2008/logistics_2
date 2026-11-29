from __future__ import annotations

import secrets
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query

from app.api.dependencies import DbSession, get_shipments_or_404
from app.core.config import get_settings
from app.core.errors import APIError, unprocessable
from app.schemas.admin import AdminAssignRequest, AutoAssignRequest, ReleaseRequest
from app.services import admin_service


def require_admin_key(x_admin_key: Optional[str] = Header(None)) -> None:
    """If ADMIN_API_KEY is set, every /admin call must send it in the X-Admin-Key header."""
    key = get_settings().admin_api_key
    if key and not secrets.compare_digest(x_admin_key or "", key):
        raise APIError(401, "INVALID_ADMIN_KEY", "Missing or invalid X-Admin-Key header.")


router = APIRouter(prefix="/admin", tags=["Admin console"], dependencies=[Depends(require_admin_key)])


@router.get("/overview", summary="Waiting loads (most urgent first) plus the live fleet")
def overview(db: DbSession):
    return admin_service.overview(db)


@router.get("/loads", summary="Loads waiting for a truck, most urgent first")
def loads(db: DbSession, urgency: Optional[str] = Query(None, description="critical | high | normal")):
    rows = admin_service.open_loads(db)
    if urgency:
        wanted = urgency.strip().capitalize()
        if wanted not in ("Critical", "High", "Normal"):
            raise unprocessable("INVALID_URGENCY", "urgency must be critical, high or normal.")
        rows = [r for r in rows if r["urgency"]["level"] == wanted]
    return {"count": len(rows), "loads": rows}


@router.get("/loads/{shipment_id}/suggestions", summary="Best trucks for one load, in plain language")
def suggestions(shipment_id: str, db: DbSession, limit: int = Query(8, ge=1, le=20)):
    return admin_service.suggest_for_load(db, get_shipments_or_404(db, [shipment_id])[0], limit=limit)


@router.post("/assign", summary="Assign one load to one truck (all safety/capacity/route checks still apply)")
def assign(body: AdminAssignRequest, db: DbSession):
    return admin_service.assign_load(db, body.truck_id, body.shipment_id, body.kind)


@router.post("/auto-assign", summary="Give waiting loads their best truck, most urgent first (dryRun=true only previews)")
def auto_assign(body: AutoAssignRequest, db: DbSession):
    return admin_service.auto_assign(db, body.dry_run, body.limit)


@router.post("/trucks/{truck_id}/release", summary="Relieve a truck: cancel unstarted bookings and free it")
def release(truck_id: str, db: DbSession, body: ReleaseRequest = ReleaseRequest()):
    return admin_service.release_truck(db, truck_id, body.reason)


@router.delete("/trucks/{truck_id}", summary="Remove a truck from the fleet (only when it has no open bookings)")
def delete_truck(truck_id: str, db: DbSession):
    return admin_service.delete_truck(db, truck_id)
