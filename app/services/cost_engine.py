"""Freight cost ESTIMATION (illustrative rate card - NOT market quotations).

trip cost = vehicle base cost + cost_per_km * distance + cost_per_km * detour + handling per shipment.
Consolidated cost is allocated with a weighted model: share_i = f * weight_i/sum(weight)
+ (1-f) * volume_i/sum(volume)  (f = ALLOCATION_WEIGHT_FACTOR, default 0.7). Allocation is done
in integer paise (largest-remainder method) so allocations ALWAYS sum exactly to the trip cost.
"""
from __future__ import annotations

from typing import Iterable, Optional

from app.core.config import get_settings
from app.core.constants import VEHICLE_TYPES
from app.utils.helpers import parse_temperature, round2
from app.utils.routing import city_km, plan_route

DISCLAIMER = "Illustrative estimates from a configurable prototype rate card; not real market quotations."


def needs_reefer(shipments: Iterable) -> bool:
    return any(parse_temperature(s.temperature_req) is not None for s in shipments)


def vehicle_for(weight_kg: float, volume_m3: float, reefer: bool = False) -> Optional[str]:
    """Smallest vehicle type that fits (reefer types are used ONLY when temperature control is needed)."""
    best = None
    for name, v in VEHICLE_TYPES.items():
        if v["reefer"] != reefer:
            continue
        if weight_kg <= v["max_weight_kg"] and volume_m3 <= v["max_volume_m3"]:
            if best is None or v["max_weight_kg"] < VEHICLE_TYPES[best]["max_weight_kg"]:
                best = name
    return best


def trip_cost(vehicle_type: str, distance_km: float, detour_km: float = 0.0, n_shipments: int = 1,
              handling_per_shipment: Optional[float] = None) -> dict:
    v = VEHICLE_TYPES[vehicle_type]
    h = get_settings().handling_charge_per_shipment if handling_per_shipment is None else handling_per_shipment
    base, dist = v["base_cost"], v["cost_per_km"] * distance_km
    det, hand = v["cost_per_km"] * max(0.0, detour_km), h * n_shipments
    return {
        "vehicleType": vehicle_type, "distanceKm": round(distance_km, 1), "detourKm": round(max(0.0, detour_km), 1),
        "baseCost": round2(base), "distanceCost": round2(dist), "detourCost": round2(det),
        "handlingCost": round2(hand), "total": round2(base + dist + det + hand),
    }


def individual_cost(s) -> dict:
    reefer = needs_reefer([s])
    veh = vehicle_for(s.weight_kg, s.volume_m3, reefer) or ("Reefer Truck" if reefer else "Heavy Truck")
    return trip_cost(veh, city_km(s.origin, s.destination), 0.0, 1)


def allocate_cost(total: float, weights: list, volumes: list, wf: Optional[float] = None) -> list:
    """Return integer-paise allocations that sum EXACTLY to round(total*100)."""
    wf = get_settings().allocation_weight_factor if wf is None else min(1.0, max(0.0, wf))
    tw, tv = sum(weights) or 1.0, sum(volumes) or 1.0
    shares = [wf * w / tw + (1 - wf) * v / tv for w, v in zip(weights, volumes)]
    total_p = int(round(total * 100))
    raw = [total_p * s for s in shares]
    floors = [int(x) for x in raw]
    order = sorted(range(len(raw)), key=lambda i: (-(raw[i] - floors[i]), i))
    for i in order[: total_p - sum(floors)]:
        floors[i] += 1
    return floors


def group_cost(shipments: Iterable, route_km: float, vehicle_type: Optional[str] = None,
               detour_km: float = 0.0, wf: Optional[float] = None) -> dict:
    cfg = get_settings()
    wf = cfg.allocation_weight_factor if wf is None else wf
    ships = list(shipments)
    tw, tv = sum(s.weight_kg for s in ships), sum(s.volume_m3 for s in ships)
    reefer = needs_reefer(ships)
    veh = vehicle_type or vehicle_for(tw, tv, reefer) or ("Reefer Truck" if reefer else "Heavy Truck")
    trip = trip_cost(veh, route_km, detour_km, len(ships))
    shared = trip["total"]
    indiv = [individual_cost(s) for s in ships]
    ind_total = round2(sum(i["total"] for i in indiv))
    paise = allocate_cost(shared, [s.weight_kg for s in ships], [s.volume_m3 for s in ships], wf)
    total_p = sum(paise) or 1
    per, biz = [], {}
    for s, ic, p in zip(ships, indiv, paise):
        per.append({
            "shipmentId": s.id, "businessName": s.business_name, "category": s.category, "weightKg": s.weight_kg,
            "volumeM3": s.volume_m3, "allocationShare": round(p / total_p, 4), "individualCost": ic["total"],
            "sharedCost": round2(p / 100), "savings": round2(ic["total"] - p / 100),
        })
        b = biz.setdefault(s.business_name, {"shipmentIds": [], "weight": 0.0, "indiv": 0.0, "paise": 0})
        b["shipmentIds"].append(s.id)
        b["weight"] += s.weight_kg
        b["indiv"] += ic["total"]
        b["paise"] += p
    allocations = [
        {"businessName": n, "shipmentIds": b["shipmentIds"], "weightSharePct": round(100 * b["weight"] / (tw or 1), 1),
         "individualCost": round2(b["indiv"]), "sharedCost": round2(b["paise"] / 100), "savings": round2(b["indiv"] - b["paise"] / 100)}
        for n, b in biz.items()
    ]
    savings = round2(ind_total - shared)
    return {
        "vehicleType": veh, "routeKm": round(route_km, 1), "sharedTrip": trip,
        "individualTotal": ind_total, "sharedTotal": shared, "savings": savings,
        "savingsPct": round(100 * savings / ind_total, 1) if ind_total else 0.0,
        "perShipment": per, "allocations": allocations,
        "costPerKm": round2(shared / route_km) if route_km else 0.0,
        "allocationModel": {"weightFactor": wf, "volumeFactor": round(1 - wf, 3), "method": "weighted weight/volume share, largest-remainder rounding"},
        "disclaimer": DISCLAIMER,
    }


def estimate(shipments: Iterable, truck_type: Optional[str] = None, detour_km: float = 0.0, route_km: Optional[float] = None) -> dict:
    ships = list(shipments)
    plan = plan_route(ships)
    return group_cost(ships, plan["total_km"] if route_km is None else route_km, truck_type, detour_km)
