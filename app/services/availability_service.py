"""Simple availability search: "which trucks could carry my goods from A (to B)?"

Plain-language categories instead of scores:
  free          parked and empty - can take a new load now
  empty_return  coming back from a delivery with nothing on board (empty run)
  return_space  coming back with some cargo and room for more
  on_the_way    heading to its drop with room for more

Positions are simulated city-level; distances are estimates; prices are illustrative rate-card values (INR).
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.core.config import get_settings
from app.core.errors import unprocessable
from app.models.entities import Truck
from app.services.cost_engine import trip_cost
from app.services.fleet_state import movement_info
from app.utils.distance import canonical_city, city_coords, project_on_segment, road_km
from app.utils.routing import city_km, coords

KINDS = ("free", "empty_return", "return_space", "on_the_way")
KIND_LABEL = {
    "free": "Free now",
    "empty_return": "Coming back empty",
    "return_space": "Coming back with space",
    "on_the_way": "On the way - has space",
}
NOTE = "Truck positions are simulated (city level). Distances are estimates; prices are indicative full-truck rates from an illustrative rate card."


def classify(info: dict) -> Optional[str]:
    phase = info["phase"]
    if phase == "idle":
        return "free"
    if phase == "returning":
        return "return_space" if info["hasCargo"] else "empty_return"
    if phase == "outbound":
        return "on_the_way"
    return None


def _city(value: str, field: str) -> str:
    c = canonical_city(str(value).split(",")[0])
    if c is None:
        raise unprocessable("UNKNOWN_CITY", f"{field}: '{value}' is not a known city (try Coimbatore, Tiruppur, Salem, Chennai, Bengaluru, Kochi, Madurai, Trichy).")
    return c


def search(db, origin: str, destination: Optional[str] = None, weight_kg: Optional[float] = None, volume_m3: Optional[float] = None,
           kinds: Optional[list] = None, limit: int = 20) -> dict:
    cfg = get_settings()
    o = _city(origin, "from")
    d = _city(destination, "to") if destination else None
    if d == o:
        raise unprocessable("SAME_CITY", "'From' and 'To' must be different cities.")
    wanted = set(kinds or KINDS)
    bad = wanted - set(KINDS)
    if bad:
        raise unprocessable("INVALID_KIND", f"Unknown kind(s): {', '.join(sorted(bad))}. Use: {', '.join(KINDS)}.")
    P, D = coords(o), (coords(d) if d else None)
    tol = cfg.corridor_tolerance_km

    rows, too_small, off_route = [], 0, 0
    for t in db.query(Truck).order_by(Truck.id).all():
        info = movement_info(t)
        kind = classify(info)
        if kind is None or not info["canTakeMoreLoad"] or kind not in wanted:
            continue
        if (weight_kg and weight_kg > info["spaceLeftKg"] + 1e-6) or (volume_m3 and volume_m3 > info["spaceLeftM3"] + 1e-6):
            too_small += 1
            continue
        cur = (t.lat, t.lng)
        to_pickup = road_km(cur, P)
        extra = to_pickup
        heading = ""
        if kind == "free":
            if to_pickup > cfg.max_detour_km:
                off_route += 1
                continue
        else:
            heading = (t.destination if kind == "on_the_way" else (t.destination or t.return_destination)) or ""
            end = city_coords(heading)
            if end is None:
                off_route += 1
                continue
            off_p, raw_p, _ = project_on_segment(P, cur, end)
            if off_p > tol or raw_p < -0.05:
                off_route += 1
                continue
            if D:
                off_d, raw_d, _ = project_on_segment(D, cur, end)
                if off_d > tol or raw_d < raw_p - 0.05:
                    off_route += 1
                    continue
                extra = max(0.0, to_pickup + road_km(P, D) + road_km(D, end) - road_km(cur, end))
            else:
                extra = max(0.0, to_pickup + road_km(P, end) - road_km(cur, end))

        if kind == "free":
            headline = f"Free truck in {t.location_name or 'its yard'}"
        elif kind == "empty_return":
            headline = f"Coming back empty to {heading}"
        elif kind == "return_space":
            headline = f"Coming back to {heading} with space left"
        else:
            headline = f"Heading to {heading}, has space left"
        detail = f"{info['spaceLeftKg']:,.0f} kg free of {t.max_weight_kg:,.0f} kg ({info['spaceLeftPct']}%) - {to_pickup:,.0f} km from {o}"
        price = trip_cost(t.truck_type, city_km(o, d), 0.0, 1)["total"] if d else None
        rows.append({
            "truckId": t.id, "registrationNumber": t.registration_number, "driver": t.driver or "", "truckType": t.truck_type,
            "kind": kind, "kindLabel": KIND_LABEL[kind], "headline": headline, "detail": detail,
            "locationName": t.location_name or "", "location": {"lat": round(t.lat, 5), "lng": round(t.lng, 5)}, "goingTo": heading,
            "spaceLeftKg": info["spaceLeftKg"], "spaceLeftM3": info["spaceLeftM3"], "spaceLeftPct": info["spaceLeftPct"],
            "maxWeightKg": t.max_weight_kg, "distanceToPickupKm": round(to_pickup, 1), "extraKm": round(extra, 1),
            "indicativePrice": price,
            "_rank": to_pickup + (0 if kind in ("free", "empty_return") else 25),
        })
    rows.sort(key=lambda r: (r["_rank"], r["truckId"]))
    for r in rows:
        r.pop("_rank")
    rows = rows[:limit]
    return {
        "query": {"from": o, "to": d, "weightKg": weight_kg, "volumeM3": volume_m3},
        "count": len(rows), "results": rows, "hiddenTooSmall": too_small, "hiddenOffRoute": off_route,
        "currency": "INR", "note": NOTE,
    }
