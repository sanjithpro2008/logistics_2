"""Route planning + scheduling helpers (ESTIMATES built on city-level coordinates).

Nothing here is real road routing or GPS: distances come from utils.distance.road_km
(straight-line x route multiplier) and times from a configurable average speed.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable, Optional

from app.core.config import get_settings
from app.utils.distance import city_coords, road_km


def coords(city: str):
    c = city_coords(city)
    if c is None:
        raise ValueError(f"Unknown city '{city}'")
    return c


def city_km(a: str, b: str) -> float:
    """ESTIMATED road km between two simulated cities."""
    return 0.0 if a == b else road_km(coords(a), coords(b))


def travel_hours(km: float, speed: Optional[float] = None) -> float:
    s = speed or get_settings().avg_speed_kmh
    return km / s if s > 0 else 0.0


def plan_route(shipments: Iterable) -> dict:
    """Pickups first (nearest-neighbour from the longest shipment's origin), then drops.

    Returns {"stops": [(city, "pickup"|"drop"), ...], "legs": [km...], "total_km", "first", "last"}.
    """
    ships = list(shipments)
    anchor = max(ships, key=lambda s: (city_km(s.origin, s.destination), s.id))
    remaining = list(dict.fromkeys(s.origin for s in ships))
    order = [anchor.origin]
    remaining.remove(anchor.origin)
    cur = anchor.origin
    while remaining:
        nxt = min(remaining, key=lambda c: (city_km(cur, c), c))
        order.append(nxt)
        remaining.remove(nxt)
        cur = nxt
    drops = list(dict.fromkeys(s.destination for s in ships))
    dorder = []
    while drops:
        nxt = min(drops, key=lambda c: (city_km(cur, c), c))
        dorder.append(nxt)
        drops.remove(nxt)
        cur = nxt
    stops = [(c, "pickup") for c in order] + [(c, "drop") for c in dorder]
    legs, total = [], 0.0
    for (a, _), (b, _) in zip(stops, stops[1:]):
        d = city_km(a, b)
        legs.append(round(d, 1))
        total += d
    return {"stops": stops, "legs": legs, "total_km": round(total, 1), "first": stops[0][0], "last": stops[-1][0]}


def route_label(plan: dict) -> str:
    cities: list = []
    for c, _ in plan["stops"]:
        if not cities or cities[-1] != c:
            cities.append(c)
    return " \u2192 ".join(cities)


def schedule(plan: dict, arrive_first: datetime, shipments: Iterable) -> dict:
    """Walk the plan starting when the truck ARRIVES at the first stop.

    Waits at pickups for the latest pickup-window start. Returns
    {"drops": {city: delivery_eta}, "late": [shipment ids whose pickup window is missed]}.
    """
    cfg = get_settings()
    ships = list(shipments)
    t, prev = arrive_first, None
    drops: dict = {}
    late: list = []
    for city, kind in plan["stops"]:
        if prev is not None and prev != city:
            t += timedelta(hours=travel_hours(city_km(prev, city)))
        if kind == "pickup":
            here = [s for s in ships if s.origin == city]
            if here:
                t = max(t, max(s.pickup_start for s in here))
                late += [s.id for s in here if t > s.pickup_end]
            t += timedelta(hours=cfg.loading_hours)
        else:
            t += timedelta(hours=cfg.unloading_hours)
            drops[city] = t
        prev = city
    return {"drops": drops, "late": late}


def missed_deadlines(sched: dict, shipments: Iterable) -> list:
    return [s.id for s in shipments if sched["drops"].get(s.destination) and sched["drops"][s.destination] > s.delivery_deadline]
