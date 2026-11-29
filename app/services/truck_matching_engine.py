"""Truck matching: HARD constraints first (status, capacity, reefer, route, timing, safety),
THEN a weighted ranking. A score can never make an unsafe or infeasible match acceptable.

All truck positions/routes are SIMULATED; all distances/times are ESTIMATES.
Scoring weights (route 40 / capacity 25 / time 20 / detour 15) are configurable prototype values.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from app.core.config import get_settings
from app.core.constants import ELIGIBLE_FORWARD_STATUSES, VEHICLE_TYPES
from app.models.entities import Truck
from app.services.cost_engine import needs_reefer, trip_cost
from app.services.safety_engine import Screening, screen
from app.utils.distance import city_coords, project_on_segment, road_km
from app.utils.helpers import clamp, iso_z, utcnow
from app.utils.routing import coords, missed_deadlines, plan_route, schedule, travel_hours


@dataclass
class GroupCtx:
    shipments: list
    plan: dict
    total_w: float
    total_v: float
    reefer: bool
    now: datetime


def build_ctx(shipments, now: Optional[datetime] = None) -> GroupCtx:
    ships = list(shipments)
    return GroupCtx(ships, plan_route(ships), sum(s.weight_kg for s in ships), sum(s.volume_m3 for s in ships), needs_reefer(ships), now or utcnow())


def suitability(score01: float) -> str:
    return "Excellent" if score01 >= 0.8 else "Good" if score01 >= 0.6 else "Fair" if score01 >= 0.4 else "Marginal"


def evaluate_truck(truck: Truck, ctx: GroupCtx) -> tuple:
    """Return (match_dict, None) if the truck passes ALL hard constraints, else (None, reason)."""
    cfg = get_settings()
    if truck.status not in ELIGIBLE_FORWARD_STATUSES:
        return None, f"truck status '{truck.status}' cannot take new loads"
    avail_w, avail_v = truck.max_weight_kg - truck.loaded_weight_kg, truck.max_volume_m3 - truck.loaded_volume_m3
    if ctx.total_w > avail_w + 1e-6:
        return None, f"weight {ctx.total_w:.0f} kg exceeds available capacity {avail_w:.0f} kg"
    if ctx.total_v > avail_v + 1e-6:
        return None, f"volume {ctx.total_v:.1f} m3 exceeds available volume {avail_v:.1f} m3"
    if ctx.reefer and not VEHICLE_TYPES[truck.truck_type]["reefer"]:
        return None, "temperature-controlled cargo requires a reefer truck"
    cur, pick, drop = (truck.lat, truck.lng), coords(ctx.plan["first"]), coords(ctx.plan["last"])
    to_pick = road_km(cur, pick)
    if truck.status == "Available":
        detour = to_pick
        if detour > cfg.max_detour_km:
            return None, f"pickup is {detour:.0f} km from the truck (limit {cfg.max_detour_km:.0f} km)"
        route01 = 1 - clamp(detour / cfg.max_detour_km)
    else:
        dest = city_coords(truck.destination or "")
        if dest is None:
            return None, "truck has no known destination/route"
        tol = cfg.corridor_tolerance_km
        off_p, raw_p, _ = project_on_segment(pick, cur, dest)
        off_d, raw_d, _ = project_on_segment(drop, cur, dest)
        if off_p > tol or off_d > tol:
            return None, f"pickup/drop-off lie {max(off_p, off_d):.0f} km off the truck's remaining route (limit {tol:.0f} km)"
        if raw_p < -0.05:
            return None, "pickup is behind the truck's current position"
        if raw_d < raw_p - 0.05:
            return None, "drop-off lies before the pickup along the truck's route"
        detour = max(0.0, to_pick + road_km(pick, drop) + road_km(drop, dest) - road_km(cur, dest))
        if detour > cfg.max_detour_km:
            return None, f"detour {detour:.0f} km exceeds the limit {cfg.max_detour_km:.0f} km"
        route01 = 1 - clamp((off_p + off_d) / (2 * tol))
    arrive = ctx.now + timedelta(hours=travel_hours(to_pick))
    sched = schedule(ctx.plan, arrive, ctx.shipments)
    if sched["late"]:
        return None, f"truck cannot reach the pickup before the window closes ({', '.join(sched['late'])})"
    missed = missed_deadlines(sched, ctx.shipments)
    if missed:
        return None, f"delivery deadline would be missed ({', '.join(missed)})"
    eta = max(sched["drops"].values())
    slack_h = min((s.delivery_deadline - sched["drops"][s.destination]).total_seconds() / 3600 for s in ctx.shipments)
    util = min(1.0, max((truck.loaded_weight_kg + ctx.total_w) / truck.max_weight_kg, (truck.loaded_volume_m3 + ctx.total_v) / truck.max_volume_m3))
    time01 = clamp(slack_h / cfg.time_slack_norm_hours)
    detour01 = 1 - clamp(detour / cfg.max_detour_km)
    score = 100 * (cfg.w_route * route01 + cfg.w_capacity * util + cfg.w_time * time01 + cfg.w_detour * detour01)
    cost = trip_cost(truck.truck_type, ctx.plan["total_km"], detour, len(ctx.shipments))
    reasoning = [
        f"Route: {suitability(route01).lower()} fit ({'positioning ' if truck.status == 'Available' else 'on-route detour '}{detour:.0f} km, estimated).",
        f"Capacity: {ctx.total_w:.0f} kg / {ctx.total_v:.1f} m3 fits {avail_w:.0f} kg / {avail_v:.1f} m3 free; utilisation after loading {util * 100:.0f}%.",
        f"Timing: pickup window met; earliest delivery slack {slack_h:.1f} h (simulated schedule).",
        f"Estimated trip cost INR {cost['total']:.0f} on a {truck.truck_type} (illustrative rate card).",
    ]
    if ctx.reefer:
        reasoning.append("Reefer truck satisfies the temperature-control requirement.")
    return {
        "truckId": truck.id, "registrationNumber": truck.registration_number, "driver": truck.driver, "truckType": truck.truck_type,
        "totalCapacityKg": truck.max_weight_kg, "totalVolumeM3": truck.max_volume_m3, "loadedWeightKg": truck.loaded_weight_kg,
        "availableCapacityKg": round(avail_w, 1), "availableVolumeM3": round(avail_v, 2),
        "routeCompatible": True, "routeSuitability": suitability(route01), "detourKm": round(detour, 1),
        "deliveryFeasible": True, "estimatedArrival": iso_z(eta), "slackHours": round(slack_h, 1),
        "capacityUtilizationPct": round(util * 100, 1), "estimatedCost": cost["total"], "matchingScore": round(score, 1),
        "scoreBreakdown": {"route": round(100 * cfg.w_route * route01, 1), "capacity": round(100 * cfg.w_capacity * util, 1),
                           "time": round(100 * cfg.w_time * time01, 1), "detour": round(100 * cfg.w_detour * detour01, 1)},
        "matchReasoning": reasoning,
    }, None


def rank_trucks(db, shipments, now: Optional[datetime] = None, limit: int = 10, screening: Optional[Screening] = None) -> dict:
    """Safety gate -> hard constraints -> ranking. Returns {blocked, screening, matches, rejected, message}."""
    ships = list(shipments)
    sc = screening or screen(ships)
    if not sc.passes:
        return {"blocked": True, "screening": sc, "matches": [], "rejected": [],
                "message": f"Safety screening is {sc.status.value}; trucks cannot be matched until it is resolved."}
    ctx = build_ctx(ships, now)
    matches, rejected = [], []
    for t in db.query(Truck).order_by(Truck.id).all():
        m, why = evaluate_truck(t, ctx)
        if m:
            matches.append(m)
        else:
            rejected.append({"truckId": t.id, "reason": why})
    matches.sort(key=lambda m: (-m["matchingScore"], m["truckId"]))
    return {"blocked": False, "screening": sc, "matches": matches[:limit], "rejected": rejected, "message": ""}


def best_truck_id(db, shipments, now: Optional[datetime] = None) -> Optional[str]:
    res = rank_trucks(db, shipments, now, limit=1)
    return res["matches"][0]["truckId"] if res["matches"] else None
