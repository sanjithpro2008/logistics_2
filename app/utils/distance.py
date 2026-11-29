"""Distance / geometry helpers.

IMPORTANT: every distance here is an ESTIMATE. We compute great-circle (straight-line)
distance between city-level coordinates and multiply by a configurable multiplier to
approximate road distance. This is NOT real road routing.
"""
from __future__ import annotations

import math
from typing import Optional

from app.core.config import get_settings
from app.core.constants import CITIES

Point = tuple  # (lat, lng)
EARTH_RADIUS_KM = 6371.0088
DISTANCE_NOTE = "Estimated distance (straight-line x route multiplier), not actual road routing."


def haversine_km(a: Point, b: Point) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    dlat, dlng = lat2 - lat1, lng2 - lng1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def road_km(a: Point, b: Point, multiplier: Optional[float] = None) -> float:
    """ESTIMATED road distance = straight-line distance x multiplier."""
    m = get_settings().route_multiplier if multiplier is None else multiplier
    return haversine_km(a, b) * m


def city_coords(name: str) -> Optional[Point]:
    if not name:
        return None
    key = name.strip().lower()
    for city, pt in CITIES.items():
        if city.lower() == key:
            return pt
    return None


def canonical_city(name: str) -> Optional[str]:
    key = (name or "").strip().lower()
    for city in CITIES:
        if city.lower() == key:
            return city
    return None


def nearest_city(p: Point) -> tuple:
    """Return (city_name, straight_line_km)."""
    best = min(CITIES.items(), key=lambda kv: haversine_km(p, kv[1]))
    return best[0], haversine_km(p, best[1])


def _xy(p: Point, lat0: float) -> tuple:
    k = math.radians(1) * EARTH_RADIUS_KM
    return p[1] * k * math.cos(math.radians(lat0)), p[0] * k


def project_on_segment(p: Point, a: Point, b: Point) -> tuple:
    """Return (distance_km_to_segment, raw_fraction, clamped_fraction) using a local
    equirectangular projection (fine at city-to-city scale)."""
    lat0 = (p[0] + a[0] + b[0]) / 3
    px, py = _xy(p, lat0)
    ax, ay = _xy(a, lat0)
    bx, by = _xy(b, lat0)
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    raw = 0.0 if l2 == 0 else ((px - ax) * dx + (py - ay) * dy) / l2
    t = max(0.0, min(1.0, raw))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy), raw, t


def point_to_segment_km(p: Point, a: Point, b: Point) -> float:
    return project_on_segment(p, a, b)[0]


def move_towards(a: Point, b: Point, straight_km: float) -> Point:
    """Move from a towards b by straight_km (linear interpolation)."""
    total = haversine_km(a, b)
    if total <= 1e-9 or straight_km >= total:
        return b
    f = straight_km / total
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)


def interpolate(a: Point, b: Point, fraction: float) -> Point:
    return (a[0] + (b[0] - a[0]) * fraction, a[1] + (b[1] - a[1]) * fraction)
