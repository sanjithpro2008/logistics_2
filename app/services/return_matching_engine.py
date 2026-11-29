"""Return-load (backhaul) matching.

A truck only has a return opportunity when it is genuinely on a trip: status In Transit,
Unloading or Returning (an Available/Loading truck is NOT assumed to be returning just because a
destination is known). Return capacity accounts for load already committed on the return leg, and
the SAME safety screening used for forward cargo is applied (together with cargo already assigned
to that truck's return leg). Distances/times are estimates on simulated truck positions.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from app.core.config import get_settings
from app.core.constants import SAFETY_LABELS, VEHICLE_TYPES
from app.core.constants import ScreeningStatus as S
from app.core.errors import conflict, not_found
from app.models.entities import Assignment, ReturnMatch, Shipment, Truck
from app.services.cost_engine import individual_cost, needs_reefer
from app.services.safety_engine import screen
from app.streaming import event_producer as ev
from app.utils.distance import city_coords, project_on_segment, road_km
from app.utils.helpers import clamp, iso_z, next_id, utcnow
from app.utils.routing import coords, travel_hours

RETURN_STATUSES = ("In Transit", "Unloading", "Returning")


def truck_return_context(truck: Truck, now: datetime):
    """Return (ctx, None) or (None, reason) describing the truck's return leg."""
    cfg = get_settings()
    if truck.status not in RETURN_STATUSES:
        return None, f"truck status '{truck.status}' has no return-trip opportunity (only {', '.join(RETURN_STATUSES)})"
    if not truck.return_destination or city_coords(truck.return_destination) is None:
        return None, "truck has no return destination"
    end = coords(truck.return_destination)
    if truck.status == "Returning":
        start, ready = (truck.lat, truck.lng), now
    else:
        dest = city_coords(truck.destination or "")
        if dest is None:
            return None, "truck has no known forward destination"
        start = dest
        if truck.status == "Unloading":
            ready = now + timedelta(hours=cfg.unloading_hours)
        else:
            arrive = truck.eta or now + timedelta(hours=travel_hours(road_km((truck.lat, truck.lng), dest)))
            ready = max(now, arrive) + timedelta(hours=cfg.unloading_hours)
    leg_km = road_km(start, end)
    if leg_km < 20:
        return None, "return leg is too short to carry cargo"
    return {"start": start, "end": end, "ready": ready, "leg_km": leg_km,
            "avail_w": truck.max_weight_kg - truck.return_weight_kg, "avail_v": truck.max_volume_m3 - truck.return_volume_m3}, None


def evaluate_return(truck: Truck, s: Shipment, ctx: dict, existing: list) -> tuple:
    """Return (match_dict, None) or (None, reason). Safety is checked together with `existing` return cargo."""
    cfg = get_settings()
    sc = screen(list(existing) + [s])
    if not sc.passes:
        return None, f"safety screening {sc.status.value}"
    if s.weight_kg > ctx["avail_w"] + 1e-6 or s.volume_m3 > ctx["avail_v"] + 1e-6:
        return None, "exceeds the truck's remaining return capacity"
    if needs_reefer([s]) and not VEHICLE_TYPES[truck.truck_type]["reefer"]:
        return None, "temperature-controlled cargo requires a reefer truck"
    start, end, tol = ctx["start"], ctx["end"], cfg.corridor_tolerance_km
    P, D = coords(s.origin), coords(s.destination)
    off_p, raw_p, _ = project_on_segment(P, start, end)
    off_d, raw_d, _ = project_on_segment(D, start, end)
    if off_p > tol or off_d > tol:
        return None, f"cargo lies {max(off_p, off_d):.0f} km off the return corridor (limit {tol:.0f} km)"
    if raw_p < -0.05 or raw_d < raw_p - 0.05:
        return None, "cargo direction does not follow the return corridor"
    extra = max(0.0, road_km(start, P) + road_km(P, D) + road_km(D, end) - ctx["leg_km"])
    if extra > cfg.max_detour_km:
        return None, f"additional distance {extra:.0f} km exceeds the limit {cfg.max_detour_km:.0f} km"
    arrive = ctx["ready"] + timedelta(hours=travel_hours(road_km(start, P)))
    begin = max(arrive, s.pickup_start)
    if begin > s.pickup_end:
        return None, "truck cannot reach the pickup before its window closes"
    eta = begin + timedelta(hours=cfg.loading_hours + travel_hours(road_km(P, D)) + cfg.unloading_hours)
    if eta > s.delivery_deadline:
        return None, "delivery deadline would be missed"
    slack_h = (s.delivery_deadline - eta).total_seconds() / 3600
    util = min(1.0, max((truck.return_weight_kg + s.weight_kg) / truck.max_weight_kg, (truck.return_volume_m3 + s.volume_m3) / truck.max_volume_m3))
    route01, time01, detour01 = 1 - clamp((off_p + off_d) / (2 * tol)), clamp(slack_h / cfg.time_slack_norm_hours), 1 - clamp(extra / cfg.max_detour_km)
    score = 100 * (cfg.w_route * route01 + cfg.w_capacity * util + cfg.w_time * time01 + cfg.w_detour * detour01)
    rate = VEHICLE_TYPES[truck.truck_type]["cost_per_km"]
    add_cost = round(rate * extra + cfg.handling_charge_per_shipment, 2)
    return {
        "truckId": truck.id, "shipmentId": s.id, "businessName": s.business_name, "cargoName": s.cargo_name,
        "cargoCategory": s.category, "weightKg": s.weight_kg, "volumeM3": s.volume_m3,
        "pickup": s.origin, "destination": s.destination,
        "additionalDistanceKm": round(extra, 1), "estimatedAdditionalCost": add_cost,
        "shipmentIndividualCost": individual_cost(s)["total"],
        "safetyStatus": SAFETY_LABELS[sc.status.value], "compatibilityStatus": sc.status.value,
        "screeningReasons": sc.reasons, "matchingScore": round(score, 1),
        "estimatedPickupArrival": iso_z(begin), "estimatedDelivery": iso_z(eta),
        "reasoning": [
            f"Truck {truck.id} ({truck.status}) returns {truck.destination if truck.status != 'Returning' else 'from its last drop'} \u2192 {truck.return_destination}; cargo lies on that corridor ({off_p:.0f}/{off_d:.0f} km off, estimated).",
            f"Additional distance {extra:.0f} km (estimated); carrier incremental cost INR {add_cost:.0f} (rate x extra km + handling; illustrative).",
            f"Fits remaining return capacity ({ctx['avail_w']:.0f} kg / {ctx['avail_v']:.1f} m3 free); timing feasible with {slack_h:.1f} h slack (simulated).",
            f"Safety screening {sc.status.value} (same rules as forward cargo; preliminary only).",
        ],
    }, None


def existing_return_shipments(db, truck_id: str) -> list:
    ids: list = []
    for a in db.query(Assignment).filter(Assignment.truck_id == truck_id, Assignment.kind == "return", Assignment.status.in_(["Confirmed", "In Transit"])).all():
        ids += a.shipment_ids or []
    return [x for x in (db.get(Shipment, i) for i in ids) if x]


def find_return_loads(db, truck_id: Optional[str] = None, now: Optional[datetime] = None, persist: bool = True) -> list:
    now = now or utcnow()
    if truck_id:
        t = db.get(Truck, truck_id)
        if not t:
            raise not_found("Truck", truck_id)
        trucks = [t]
        _, why = truck_return_context(t, now)
        if why:
            raise conflict("TRUCK_NOT_RETURN_ELIGIBLE", f"Truck {truck_id}: {why}.")
    else:
        trucks = db.query(Truck).filter(Truck.status.in_(RETURN_STATUSES)).order_by(Truck.id).all()
    pool = db.query(Shipment).filter(Shipment.status == "Available").order_by(Shipment.id).all()
    results: list = []
    for t in trucks:
        ctx, why = truck_return_context(t, now)
        if why:
            continue
        existing = existing_return_shipments(db, t.id)
        for s in pool:
            m, _ = evaluate_return(t, s, ctx, existing)
            if m:
                results.append(m)
    results.sort(key=lambda m: (-m["matchingScore"], m["truckId"], m["shipmentId"]))
    if persist:
        searched = {t.id for t in trucks}
        for old in db.query(ReturnMatch).filter(ReturnMatch.status == "Suggested").all():
            if old.truck_id in searched:
                db.delete(old)
        db.flush()
        ids = [r[0] for r in db.query(ReturnMatch.id).all()]
        for m in results:
            mid = next_id("RM-", ids)
            ids.append(mid)
            m["id"] = mid
            db.add(ReturnMatch(id=mid, truck_id=m["truckId"], shipment_id=m["shipmentId"], score=m["matchingScore"],
                               additional_km=m["additionalDistanceKm"], additional_cost=m["estimatedAdditionalCost"],
                               safety_status=m["compatibilityStatus"], payload=m))
            ev.publish(db, ev.RETURN_LOAD_MATCHED, {"truckId": m["truckId"], "shipmentId": m["shipmentId"], "score": m["matchingScore"]})
        db.commit()
    return results
