"""Admin console logic: urgency-ordered load queue, truck suggestions, manual / automatic assignment, releasing trucks.

Assignment rules are NOT re-implemented here - every assignment goes through assignment_service (safety re-screen,
capacity, route and timing checks), so the admin console can never bypass them.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.core.errors import APIError, conflict, not_found
from app.models.entities import Assignment, ConsolidationGroup, ReturnMatch, Shipment, Truck
from app.services.assignment_service import assign_return_load, assign_truck
from app.services.fleet_service import ACTIVE_ASSIGNMENT, fleet_summary, live_fleet
from app.services.fleet_state import cargo_onboard, movement_info
from app.services.return_matching_engine import evaluate_return, existing_return_shipments, truck_return_context
from app.services.safety_engine import screen
from app.services.serializers import assignment_out, truck_out
from app.services.shipment_service import release_groups_containing
from app.services.truck_matching_engine import build_ctx, evaluate_truck
from app.services.urgency import urgency_of
from app.streaming import event_producer as ev
from app.utils.distance import nearest_city, road_km
from app.utils.helpers import iso_z, utcnow
from app.utils.routing import coords


# --------------------------------------------------------------------------- queue
def open_loads(db, now: Optional[datetime] = None) -> list:
    """Loads waiting for a truck (Available, or in a recommended group), most urgent first."""
    now = now or utcnow()
    rows = db.query(Shipment).filter(Shipment.status.in_(["Available", "Consolidated"])).order_by(Shipment.id).all()
    out = []
    for s in rows:
        out.append({
            "id": s.id, "businessName": s.business_name, "cargoName": s.cargo_name, "category": s.category,
            "weightKg": s.weight_kg, "volumeM3": s.volume_m3, "origin": s.origin, "destination": s.destination,
            "pickupWindowStart": iso_z(s.pickup_start), "pickupWindowEnd": iso_z(s.pickup_end),
            "deliveryDeadline": iso_z(s.delivery_deadline), "returnLoad": bool(s.return_load), "groupId": s.group_id,
            "status": s.status, "compatibilityStatus": s.compatibility_status, "urgency": urgency_of(s, now),
        })
    out.sort(key=lambda x: (x["urgency"]["rank"], x["urgency"]["slackHours"], x["id"]))
    return out


def overview(db, now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    loads = open_loads(db, now)
    fleet = live_fleet(db, now)
    summary = fleet_summary(fleet)
    summary.update({
        "openLoads": len(loads),
        "criticalLoads": sum(1 for l in loads if l["urgency"]["level"] == "Critical"),
        "highLoads": sum(1 for l in loads if l["urgency"]["level"] == "High"),
        "onHold": db.query(Shipment).filter(Shipment.status == "Pending").count(),
    })
    return {"asOf": iso_z(now), "currency": "INR", "summary": summary, "loads": loads, "fleet": fleet}


# --------------------------------------------------------------------------- suggestions
def _reason(t: Truck, info: dict, kind: str, extra: float, to_pickup: float) -> str:
    if kind == "forward":
        if t.status == "Available":
            return f"Free truck in {t.location_name}, {to_pickup:.0f} km from pickup"
        return f"Already heading toward {t.destination} with {info['spaceLeftPct']}% space free (+{extra:.0f} km detour)"
    home = t.return_destination or t.destination
    if t.status in ("In Transit", "Unloading"):
        return f"After its drop in {t.destination} it drives back to {home} - this load is on that return trip (+{extra:.0f} km)"
    if info["emptyRun"]:
        return f"Empty run back to {home} - this load is on the way (+{extra:.0f} km)"
    return f"Coming back to {home} with {info['spaceLeftPct']}% space free (+{extra:.0f} km)"


def _evaluate(db, t: Truck, s: Shipment, ctx, pickup, now) -> Optional[dict]:
    info = movement_info(t)
    m, kind = None, None
    if t.status in ("Available", "In Transit"):
        m, _ = evaluate_truck(t, ctx)
        kind = "forward"
    if m is None and t.status in ("In Transit", "Returning", "Unloading"):
        rctx, why = truck_return_context(t, now)
        if rctx:
            m, _ = evaluate_return(t, s, rctx, existing_return_shipments(db, t.id))
            kind = "return"
    if m is None:
        return None
    to_pickup = road_km((t.lat, t.lng), pickup)
    extra = m["detourKm"] if kind == "forward" else m["additionalDistanceKm"]
    cost = m["estimatedCost"] if kind == "forward" else m["estimatedAdditionalCost"]
    return {
        "truckId": t.id, "registrationNumber": t.registration_number, "driver": t.driver or "", "truckType": t.truck_type,
        "kind": kind, "state": info["movementState"], "opportunity": info["opportunity"],
        "spaceLeftKg": info["spaceLeftKg"], "spaceLeftM3": info["spaceLeftM3"], "spaceLeftPct": info["spaceLeftPct"],
        "locationName": t.location_name or "", "distanceToPickupKm": round(to_pickup, 1), "extraKm": round(extra, 1),
        "estimatedCost": cost, "score": m["matchingScore"], "reason": _reason(t, info, kind, extra, to_pickup),
    }


def suggest_for_load(db, s: Shipment, now: Optional[datetime] = None, limit: int = 8) -> dict:
    now = now or utcnow()
    base = {"shipmentId": s.id, "currency": "INR"}
    sc = screen([s])
    if not sc.passes:
        return {**base, "blocked": True, "suggestions": [], "rejectedCount": 0,
                "message": f"Safety screening is {sc.status.value}: this load must be reviewed before it can be assigned."}
    ctx = build_ctx([s], now)
    pickup = coords(s.origin)
    found, rejected = [], 0
    for t in db.query(Truck).order_by(Truck.id).all():
        sug = _evaluate(db, t, s, ctx, pickup, now)
        if sug:
            found.append(sug)
        else:
            rejected += 1
    found.sort(key=lambda x: (-x["score"], x["distanceToPickupKm"], x["truckId"]))
    msg = "" if found else "No truck can take this load right now (capacity, route, timing or truck status)."
    return {**base, "blocked": False, "message": msg, "suggestions": found[:limit], "rejectedCount": rejected}


# --------------------------------------------------------------------------- assignment
def assign_load(db, truck_id: str, shipment_id: str, kind: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    s = db.get(Shipment, shipment_id)
    if not s:
        raise not_found("Shipment", shipment_id)
    t = db.get(Truck, truck_id)
    if not t:
        raise not_found("Truck", truck_id)
    if s.status not in ("Available", "Consolidated"):
        raise conflict("SHIPMENT_NOT_AVAILABLE", f"Shipment {s.id} is '{s.status}' and cannot be assigned.")
    dissolved = None
    if s.status == "Consolidated":
        dissolved = s.group_id
        release_groups_containing(db, [s.id])
        db.flush()
    kind = kind or ("return" if t.status in ("Returning", "Unloading") else "forward")
    try:
        if kind == "return":
            a, m = assign_return_load(db, truck_id, shipment_id, now)
        else:
            try:
                a, m = assign_truck(db, truck_id, shipment_ids=[shipment_id], now=now)
            except APIError as e:
                if e.code == "TRUCK_INFEASIBLE" and t.status == "In Transit":
                    a, m = assign_return_load(db, truck_id, shipment_id, now)
                    kind = "return"
                else:
                    raise
    except APIError:
        db.rollback()
        raise
    return {"assignment": assignment_out(a), "match": m, "kind": kind, "dissolvedGroup": dissolved}


def auto_assign(db, dry_run: bool = True, limit: int = 25, now: Optional[datetime] = None) -> dict:
    """Walk the queue from most to least urgent and give each load its best truck. dry_run only proposes."""
    now = now or utcnow()
    results, reserved = [], {}
    for item in open_loads(db, now)[:limit]:
        s = db.get(Shipment, item["id"])
        base = {"shipmentId": s.id, "cargoName": s.cargo_name, "route": f"{s.origin} \u2192 {s.destination}", "urgency": item["urgency"]["level"]}
        if s.status not in ("Available", "Consolidated"):
            continue
        res = suggest_for_load(db, s, now)
        if res["blocked"]:
            results.append({**base, "outcome": "held", "message": res["message"]})
            continue
        pick = None
        for sug in res["suggestions"]:
            rw, rv = reserved.get(sug["truckId"], (0.0, 0.0))
            if dry_run and (rw + s.weight_kg > sug["spaceLeftKg"] + 1e-6 or rv + s.volume_m3 > sug["spaceLeftM3"] + 1e-6):
                continue
            pick = sug
            break
        if not pick:
            results.append({**base, "outcome": "no_truck", "message": res["message"] or "No truck has enough room left for this load."})
            continue
        if dry_run:
            rw, rv = reserved.get(pick["truckId"], (0.0, 0.0))
            reserved[pick["truckId"]] = (rw + s.weight_kg, rv + s.volume_m3)
            results.append({**base, "outcome": "proposed", "truckId": pick["truckId"], "kind": pick["kind"], "reason": pick["reason"],
                            "estimatedCost": pick["estimatedCost"]})
        else:
            try:
                r = assign_load(db, pick["truckId"], s.id, pick["kind"], now)
                results.append({**base, "outcome": "assigned", "truckId": pick["truckId"], "kind": r["kind"], "reason": pick["reason"],
                                "assignmentId": r["assignment"]["id"], "estimatedCost": pick["estimatedCost"]})
            except APIError as e:
                results.append({**base, "outcome": "failed", "message": e.message})
    counts: dict = {}
    for r in results:
        counts[r["outcome"]] = counts.get(r["outcome"], 0) + 1
    return {"dryRun": dry_run, "currency": "INR", "counts": counts, "results": results,
            "note": "Loads are processed most urgent first. Assigning a load that sits in a recommended group dissolves that group."}


# --------------------------------------------------------------------------- release
def delete_truck(db, truck_id: str) -> dict:
    t = db.get(Truck, truck_id)
    if not t:
        raise not_found("Truck", truck_id)
    busy = db.query(Assignment).filter(Assignment.truck_id == t.id, Assignment.status.in_(ACTIVE_ASSIGNMENT)).count()
    if busy or t.status not in ("Available",):
        raise conflict("TRUCK_HAS_OPEN_BOOKINGS", f"Truck {t.id} has open bookings or is on a trip; release it (or wait for delivery) before removing it.")
    db.delete(t)
    db.commit()
    return {"success": True, "id": truck_id, "message": f"Truck {truck_id} removed from the fleet."}


def release_truck(db, truck_id: str, reason: str = "") -> dict:
    """Relieve a truck: cancel bookings that have not started and, if the truck then carries nothing, free it where it is."""
    t = db.get(Truck, truck_id)
    if not t:
        raise not_found("Truck", truck_id)
    if t.status == "Unloading":
        raise conflict("TRUCK_UNLOADING", f"Truck {t.id} is unloading; release it once unloading has finished.")
    active = db.query(Assignment).filter(Assignment.truck_id == t.id, Assignment.status.in_(ACTIVE_ASSIGNMENT)).order_by(Assignment.id).all()
    ships: dict = {}
    for a in active:
        for sid in a.shipment_ids or []:
            s = db.get(Shipment, sid)
            if s:
                ships[sid] = s
    on_road = sorted(sid for sid, s in ships.items() if s.status == "In Transit")
    if on_road or any(a.status == "In Transit" for a in active):
        raise conflict("TRUCK_HAS_CARGO_IN_TRANSIT", f"Truck {t.id} is carrying {', '.join(on_road) or 'cargo'} on the road; it can be released after delivery.")
    cancel_w = sum(a.total_weight_kg or 0.0 for a in active)
    onboard_w, _ = cargo_onboard(t)
    if t.status in ("In Transit", "Returning") and onboard_w - cancel_w > 1.0:
        raise conflict("TRUCK_HAS_CARGO_IN_TRANSIT",
                       f"Truck {t.id} is carrying about {onboard_w - cancel_w:.0f} kg that is not tied to an open booking, so it cannot be released while on the road.")
    if t.status == "Available" and not active:
        raise conflict("NOTHING_TO_RELEASE", f"Truck {t.id} is already free.")

    fw_w = sum(a.total_weight_kg or 0.0 for a in active if a.kind == "forward")
    fw_v = sum(a.total_volume_m3 or 0.0 for a in active if a.kind == "forward")
    rt_w = sum(a.total_weight_kg or 0.0 for a in active if a.kind == "return")
    rt_v = sum(a.total_volume_m3 or 0.0 for a in active if a.kind == "return")
    mirror = t.status == "Returning"
    new_ret_w, new_ret_v = max(0.0, t.return_weight_kg - rt_w), max(0.0, t.return_volume_m3 - rt_v)
    new_w = max(0.0, t.loaded_weight_kg - fw_w - (rt_w if mirror else 0.0))
    new_v = max(0.0, t.loaded_volume_m3 - fw_v - (rt_v if mirror else 0.0))
    here = nearest_city((t.lat, t.lng))[0]
    note = reason or "released by admin"
    try:
        cancelled, freed = [], []
        for a in active:
            a.status = "Cancelled"
            cancelled.append(a.id)
            if a.group_id:
                g = db.get(ConsolidationGroup, a.group_id)
                if g and g.status == "Assigned":
                    db.delete(g)
            for sid in a.shipment_ids or []:
                s = ships.get(sid)
                if s and s.status == "Assigned":
                    s.status, s.truck_id, s.group_id = "Available", None, None
                    freed.append(s.id)
        if freed:
            for rm in db.query(ReturnMatch).filter(ReturnMatch.truck_id == t.id, ReturnMatch.shipment_id.in_(freed)).all():
                db.delete(rm)
        idle = max(new_w, new_v, new_ret_w, new_ret_v) <= 1e-6
        if idle:
            payload = {"truckId": t.id, "status": "Available", "loadedWeightKg": 0.0, "loadedVolumeM3": 0.0, "returnWeightKg": 0.0,
                       "returnVolumeM3": 0.0, "destination": None, "returnDestination": None, "originCity": here, "routeCities": [here],
                       "eta": None, "tripStatus": f"Idle - available near {here} (released by admin)", "reason": note}
        else:
            payload = {"truckId": t.id, "loadedWeightKg": new_w, "loadedVolumeM3": new_v, "returnWeightKg": new_ret_w,
                       "returnVolumeM3": new_ret_v, "tripStatus": f"{t.status} - booking cancelled by admin", "reason": note}
        for sid in freed:
            ev.publish(db, ev.SHIPMENT_UPDATED, {"shipmentId": sid, "status": "Available", "truckId": None, "groupId": None})
        ev.publish(db, ev.TRUCK_STATUS_CHANGED, payload)
        db.commit()
    except Exception:
        db.rollback()
        raise
    msg = (f"Truck {t.id} released: {len(freed)} load(s) went back to the waiting list and the truck is now free."
           if freed else f"Truck {t.id} stood down near {here} and is now free for new loads.")
    return {"success": True, "truckId": t.id, "cancelledAssignments": cancelled, "freedShipments": freed, "parked": idle,
            "truck": truck_out(t), "message": msg}


# --------------------------------------------------------------------------- delete
def delete_truck(db, truck_id: str) -> dict:
    """Remove a truck from the fleet. Refused while it has open bookings or cargo on board - release it first."""
    t = db.get(Truck, truck_id)
    if not t:
        raise not_found("Truck", truck_id)
    open_bookings = db.query(Assignment).filter(Assignment.truck_id == t.id, Assignment.status.in_(ACTIVE_ASSIGNMENT)).count()
    if open_bookings:
        raise conflict("TRUCK_HAS_OPEN_BOOKINGS", f"Truck {t.id} has {open_bookings} open booking(s). Release the truck first, then delete it.")
    if t.status in ("In Transit", "Returning", "Loading", "Unloading"):
        raise conflict("TRUCK_BUSY", f"Truck {t.id} is '{t.status}'. Only a free (Available) truck can be deleted.")
    try:
        for rm in db.query(ReturnMatch).filter(ReturnMatch.truck_id == t.id).all():
            db.delete(rm)
        db.delete(t)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"success": True, "truckId": truck_id, "message": f"Truck {truck_id} deleted."}
