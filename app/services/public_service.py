"""What the public portal may see.

Anyone can open the portal, so this layer is deliberately narrow:
  * no driver names, no cargo or customer details from other people's loads;
  * trucks that are busy are listed (registered fleet) but their position and route are NOT shown;
  * the live map data only contains trucks that can take another load, plus the visitor's OWN trucks - including a vehicle
    they registered that is still waiting for admin approval.
A visitor is recognised only by `owner`, a random id their browser keeps (there are no user accounts yet).
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.core.constants import VEHICLE_TYPES
from app.models.entities import ServiceRequest
from app.services import availability_service
from app.services.fleet_service import live_fleet
from app.services.serializers import geo
from app.utils.helpers import iso_z, utcnow

LOCATION_NOTE = "Positions are simulated city-level unless a tracker sends real GPS pings."


def _label(d: dict) -> str:
    kind = availability_service.classify(d)
    if d["canTakeMoreLoad"] and kind:
        return availability_service.KIND_LABEL[kind]
    if d["phase"] in ("loading", "unloading"):
        return "Loading / unloading"
    if d["phase"] in ("outbound", "returning"):
        return "On a trip - full"
    return "Busy"


def _public_truck(d: dict, mine: bool) -> dict:
    available = bool(d["canTakeMoreLoad"])
    out = {
        "id": d["id"], "truckType": d["truckType"], "registrationNumber": d["registrationNumber"], "registrationStatus": "Approved",
        "mine": mine, "available": available, "statusLabel": _label(d), "totalCapacityKg": d["totalCapacityKg"],
        "totalVolumeM3": d["totalVolumeM3"], "homeCity": d.get("homeCity"),
    }
    if available or mine:  # busy trucks of other people never reveal where they are or where they are going
        out.update({
            "location": d["location"], "locationName": d["locationName"], "destination": d["destination"], "destinationGeo": d["destinationGeo"],
            "phase": d["phase"], "hasCargo": d["hasCargo"], "emptyRun": d["emptyRun"], "spaceLeftKg": d["spaceLeftKg"],
            "spaceLeftM3": d["spaceLeftM3"], "spaceLeftPct": d["spaceLeftPct"], "movementState": d["movementState"], "opportunity": d["opportunity"],
        })
    return out


def _pending_truck(r: ServiceRequest) -> dict:
    """A vehicle registration that is still waiting for the admin. Only its owner ever receives this."""
    p = r.payload or {}
    city = p.get("locationName") or ""
    spec = VEHICLE_TYPES.get(p.get("truckType"), {})
    max_w = p.get("maxWeightKg") or spec.get("max_weight_kg", 0)
    max_v = p.get("maxVolumeM3") or spec.get("max_volume_m3", 0)
    here = geo(city)
    dest = p.get("destination") or city
    return {
        "id": r.id, "truckType": p.get("truckType"), "registrationNumber": p.get("registrationNumber", ""), "registrationStatus": "Pending",
        "mine": True, "available": False, "statusLabel": "Awaiting admin approval", "totalCapacityKg": max_w, "totalVolumeM3": max_v,
        "homeCity": city, "location": here, "locationName": city, "destination": dest, "destinationGeo": geo(dest), "phase": "idle",
        "hasCargo": False, "emptyRun": False, "spaceLeftKg": max_w, "spaceLeftM3": max_v, "spaceLeftPct": 100,
        "movementState": "Awaiting admin approval", "opportunity": None,
    }


def public_fleet(db, owner: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    fleet = live_fleet(db, now)
    mine_ids: set = set()
    pending: list = []
    if owner:
        for r in db.query(ServiceRequest).filter(ServiceRequest.owner_token == owner, ServiceRequest.kind == "truck").all():
            if r.status == "Approved" and r.truck_id:
                mine_ids.add(r.truck_id)
            elif r.status == "Pending":
                pending.append(r)
    trucks = [_public_truck(d, d["id"] in mine_ids) for d in fleet]
    approved = list(trucks)
    trucks += [_pending_truck(r) for r in pending]
    free = [t for t in approved if t["available"]]
    summary = {
        "registered": len(approved),
        "available": len(free),
        "freeNow": sum(1 for t in free if t["phase"] == "idle"),
        "onTheWay": sum(1 for t in free if t["phase"] in ("outbound", "returning")),
        "spaceAvailableKg": round(sum(t["spaceLeftKg"] for t in free), 1),
        "mine": sum(1 for t in trucks if t["mine"]),
        "pendingMine": len(pending),
    }
    return {"asOf": iso_z(now), "locationNote": LOCATION_NOTE, "summary": summary, "trucks": trucks}


def public_search(db, origin: str, destination: Optional[str], weight_kg: Optional[float], volume_m3: Optional[float]) -> dict:
    """The availability search, minus driver names."""
    res = availability_service.search(db, origin, destination, weight_kg, volume_m3)
    for row in res["results"]:
        row.pop("driver", None)
    return res
