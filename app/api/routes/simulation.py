from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Query

from app.api.dependencies import DbSession
from app.core.errors import unprocessable
from app.models.entities import EventLog, Meta, Shipment, Truck
from app.schemas.simulation import SimulationGenerateRequest, SimulationTickRequest
from app.services import simulator
from app.streaming.condense_adapter import get_adapter
from app.utils.helpers import iso_z, to_naive_utc

router = APIRouter(prefix="/simulation", tags=["Simulation & streaming"])


def _parse_start(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return to_naive_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        raise unprocessable("INVALID_START_TIME", f"start_time '{value}' is not a valid ISO datetime.")


@router.post("/generate", summary="Generate deterministic simulated trucks, shipments and return cargo")
def generate(db: DbSession, body: Optional[SimulationGenerateRequest] = None):
    """Same seed (+ start_time) -> identical dataset. Never duplicates the whole dataset: when data already exists
    nothing is generated unless `replace=true` (wipe + regenerate) or `count=N` (append N shipments, no new trucks).
    All data is SIMULATED (city-level coordinates, invented businesses/drivers, estimated distances)."""
    body = body or SimulationGenerateRequest()
    return simulator.generate_dataset(
        db, seed=body.seed, trucks=body.trucks, shipments=body.shipments, return_loads=body.return_loads,
        replace=body.replace, count=body.count, run_engines=body.run_engines, start_time=_parse_start(body.start_time),
    )


@router.post("/reset", summary="Clear the simulated dataset (trucks, shipments, groups, assignments, events)")
def reset(db: DbSession):
    removed = simulator.reset_all(db)
    return {"success": True, "message": "Simulated dataset cleared. Call POST /simulation/generate to create a new one.", "removed": removed}


@router.post("/tick", summary="Advance the simulation (moves trucks, changes statuses) via stream events")
def tick(db: DbSession, body: Optional[SimulationTickRequest] = None):
    body = body or SimulationTickRequest()
    return simulator.tick(db, minutes=body.minutes, new_shipments=body.new_shipments, seed=body.seed)


@router.get("/status", summary="Simulation metadata and streaming mode")
def status(db: DbSession):
    meta = db.get(Meta, "simulation")
    return {
        "dataset": meta.value if meta else None,
        "totals": {"trucks": db.query(Truck).count(), "shipments": db.query(Shipment).count(), "events": db.query(EventLog).count()},
        "streaming": get_adapter().status(),
    }


@router.get("/events", summary="Recent stream events (from the event log)")
def events(db: DbSession, limit: int = Query(50, ge=1, le=500), type: Optional[str] = Query(None, description="Event type filter, e.g. TRUCK_ASSIGNED")):
    q = db.query(EventLog)
    if type:
        q = q.filter(EventLog.type == type.upper())
    rows = q.order_by(EventLog.id.desc()).limit(limit).all()
    return {
        "streaming": get_adapter().status(),
        "events": [{"id": r.event_id, "type": r.type, "timestamp": iso_z(r.ts), "source": r.source, "payload": r.payload} for r in rows],
    }
