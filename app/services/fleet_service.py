"""Live fleet view, GPS / status ingestion and fleet-level counts.

Shared by the live map, the availability search and the admin console.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Optional

from app.core.errors import conflict, not_found, unprocessable
from app.models.entities import Assignment, Shipment, Truck
from app.services.serializers import truck_out
from app.streaming import event_producer as ev
from app.utils.distance import canonical_city, city_coords, nearest_city, road_km
from app.utils.helpers import iso_z, next_id, norm_reg, utcnow
from app.utils.routing import travel_hours

if TYPE_CHECKING:  # pragma: no cover
    from app.schemas.truck import TruckCreate

PHASES = ("idle", "loading", "unloading", "outbound", "returning")
ACTIVE_ASSIGNMENT = ("Confirmed", "In Transit")


def active_loads_by_truck(db) -> dict:
    out: dict = {}
    rows = db.query(Shipment).filter(Shipment.truck_id.isnot(None), Shipment.status.in_(["Assigned", "In Transit"])).all()
    for s in rows:
        out.setdefault(s.truck_id, []).append({
            "shipmentId": s.id, "cargoName": s.cargo_name, "origin": s.origin, "destination": s.destination,
            "weightKg": s.weight_kg, "status": s.status, "returnLoad": bool(s.return_load),
        })
    return out


def live_fleet(db, now: Optional[datetime] = None) -> list:
    now = now or utcnow()
    loads = active_loads_by_truck(db)
    out = []
    for t in db.query(Truck).order_by(Truck.id).all():
        d = truck_out(t, now)
        d["activeLoads"] = loads.get(t.id, [])
        d["updatedAt"] = iso_z(now)
        out.append(d)
    return out


def fleet_summary(fleet: list) -> dict:
    def n(pred) -> int:
        return sum(1 for t in fleet if pred(t))

    return {
        "total": len(fleet),
        "movingWithShipment": n(lambda t: t["phase"] == "outbound" and t["hasCargo"]),
        "movingEmpty": n(lambda t: t["phase"] == "outbound" and not t["hasCargo"]),
        "returningWithShipment": n(lambda t: t["phase"] == "returning" and t["hasCargo"]),
        "returningEmpty": n(lambda t: t["phase"] == "returning" and not t["hasCargo"]),
        "parkedFree": n(lambda t: t["phase"] == "idle"),
        "loadingOrUnloading": n(lambda t: t["phase"] in ("loading", "unloading")),
        "withSpaceToShare": n(lambda t: t["canTakeMoreLoad"] and t["phase"] in ("outbound", "returning")),
        "emptyRuns": n(lambda t: t["emptyRun"]),
        "spaceAvailableKg": round(sum(t["spaceLeftKg"] for t in fleet if t["canTakeMoreLoad"]), 1),
    }


def create_truck_record(db, body: "TruckCreate") -> Truck:
    """Create a Truck from a validated TruckCreate: flush + publish the status event. The CALLER commits.

    Shared by POST /trucks (admin adds a truck) and by approving a vehicle-registration request."""
    c = city_coords(body.location_name)
    ids = [r[0] for r in db.query(Truck.id).all()]
    reg = (body.registration_number or "").strip().upper()
    if reg and norm_reg(reg) in {norm_reg(r[0]) for r in db.query(Truck.registration_number).all()}:
        raise conflict("DUPLICATE_REGISTRATION", f"A vehicle with registration {reg} is already in the fleet.")
    cities = list(body.route_cities) or [x for x in (body.location_name, body.destination) if x]
    t = Truck(
        id=next_id("TRK-", ids), registration_number=reg or f"SIM-{len(ids) + 1:04d}", driver=body.driver,
        company=body.company, model=body.model,
        truck_type=body.truck_type, max_weight_kg=body.max_weight_kg, max_volume_m3=body.max_volume_m3,
        loaded_weight_kg=body.loaded_weight_kg, loaded_volume_m3=body.loaded_volume_m3, return_weight_kg=0.0, return_volume_m3=0.0,
        location_name=body.location_name, lat=c[0], lng=c[1], origin_city=body.location_name, destination=body.destination,
        return_destination=body.return_destination, home_city=body.location_name, route_cities=cities, status=body.status.value,
        trip_status=body.trip_status or ("Idle" if body.status.value == "Available" else body.status.value), eta=None, speed_kmh=45.0,
    )
    db.add(t)
    db.flush()
    ev.publish(db, ev.TRUCK_STATUS_CHANGED, {"truckId": t.id, "status": t.status, "tripStatus": t.trip_status})
    return t


def _city_or_error(value: str, field: str) -> str:
    c = canonical_city(str(value).split(",")[0])
    if c is None:
        raise unprocessable("UNKNOWN_CITY", f"{field}: '{value}' is not one of the simulated cities.")
    return c


def update_location(db, truck_id: str, lat: float, lng: float, speed_kmh: Optional[float] = None,
                    location_name: Optional[str] = None, now: Optional[datetime] = None) -> Truck:
    """Apply a GPS ping. Written directly (no per-ping event-log row) so high-frequency tracking does not bloat the event log."""
    now = now or utcnow()
    t = db.get(Truck, truck_id)
    if not t:
        raise not_found("Truck", truck_id)
    t.lat, t.lng = lat, lng
    city, km = nearest_city((lat, lng))
    t.location_name = location_name or (city if km < 8 else f"Near {city}")
    if speed_kmh is not None:
        t.speed_kmh = speed_kmh
    target = t.destination
    if t.status in ("In Transit", "Returning") and target and city_coords(target):
        rem = road_km((lat, lng), city_coords(target))
        t.eta = now + timedelta(hours=travel_hours(rem, t.speed_kmh or None))
    db.commit()
    try:  # mirror to the stream (Condense) without writing an event-log row
        from app.streaming.condense_adapter import get_adapter

        get_adapter().publish(t.id, ev.serialize(ev.make_event(ev.TRUCK_LOCATION_UPDATED, {"truckId": t.id, "lat": lat, "lng": lng})))
    except Exception:
        pass
    return t


def update_status(db, t: Truck, status: str, loaded_weight_kg: Optional[float] = None, loaded_volume_m3: Optional[float] = None,
                  destination: Optional[str] = None, return_destination: Optional[str] = None,
                  trip_status: Optional[str] = None) -> Truck:
    """Driver / dispatcher status update: what the truck is doing and how much cargo it really carries."""
    dest = _city_or_error(destination, "destination") if destination else None
    ret = _city_or_error(return_destination, "returnDestination") if return_destination else None
    here = nearest_city((t.lat, t.lng))[0]
    payload: dict = {"truckId": t.id, "status": status, "reason": "status update"}

    if status == "Available":
        busy = db.query(Assignment).filter(Assignment.truck_id == t.id, Assignment.status.in_(ACTIVE_ASSIGNMENT)).count()
        if busy:
            raise conflict("TRUCK_HAS_OPEN_BOOKINGS", f"Truck {t.id} still has open bookings; release the truck from the admin console first.")
        payload.update(loadedWeightKg=0.0, loadedVolumeM3=0.0, returnWeightKg=0.0, returnVolumeM3=0.0, destination=None,
                       returnDestination=None, originCity=here, routeCities=[here], eta=None,
                       tripStatus=trip_status or f"Idle - available near {here}")
    else:
        w = t.loaded_weight_kg if loaded_weight_kg is None else loaded_weight_kg
        v = t.loaded_volume_m3 if loaded_volume_m3 is None else loaded_volume_m3
        if w > t.max_weight_kg + 1e-6 or v > t.max_volume_m3 + 1e-6:
            raise unprocessable("CAPACITY_EXCEEDED", f"Loaded weight/volume exceeds truck {t.id}'s capacity ({t.max_weight_kg:.0f} kg / {t.max_volume_m3:.1f} m3).")
        if status in ("In Transit", "Returning") and not (dest or t.destination):
            raise unprocessable("DESTINATION_REQUIRED", f"A truck that is '{status}' needs a destination.")
        payload.update(loadedWeightKg=w, loadedVolumeM3=v)
        if status == "Returning":
            payload.update(returnWeightKg=w, returnVolumeM3=v)
        if dest:
            payload.update(destination=dest, routeCities=[here, dest])
        if ret:
            payload["returnDestination"] = ret
        payload["tripStatus"] = trip_status or f"{status}" + (f" to {dest or t.destination}" if status in ("In Transit", "Returning") else f" at {t.location_name}")
    ev.publish(db, ev.TRUCK_STATUS_CHANGED, payload)
    db.commit()
    return t
