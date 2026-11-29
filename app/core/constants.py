"""Domain constants: enums, simulated cities, illustrative vehicle/cost table."""
from __future__ import annotations

from enum import Enum


class TruckStatus(str, Enum):
    AVAILABLE = "Available"
    IN_TRANSIT = "In Transit"
    LOADING = "Loading"
    UNLOADING = "Unloading"
    RETURNING = "Returning"


class ShipmentStatus(str, Enum):
    AVAILABLE = "Available"
    PENDING = "Pending"            # held: needs safety review / classification
    CONSOLIDATED = "Consolidated"
    ASSIGNED = "Assigned"
    IN_TRANSIT = "In Transit"
    DELIVERED = "Delivered"
    CANCELLED = "Cancelled"


class ScreeningStatus(str, Enum):
    APPROVED_FOR_REVIEW = "APPROVED_FOR_REVIEW"
    CONDITIONAL = "CONDITIONAL"
    BLOCKED = "BLOCKED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


# Higher = more restrictive. The final screening status is the maximum severity found.
SAFETY_SEVERITY = {
    ScreeningStatus.APPROVED_FOR_REVIEW: 0,
    ScreeningStatus.CONDITIONAL: 1,
    ScreeningStatus.REVIEW_REQUIRED: 2,
    ScreeningStatus.BLOCKED: 3,
}

# Labels used by the Bolt frontend (its SafetyResult type). NOTE: "Approved" here only
# means APPROVED_FOR_REVIEW - a preliminary prototype screen, not a safety certification.
SAFETY_LABELS = {
    "APPROVED_FOR_REVIEW": "Approved",
    "CONDITIONAL": "Conditional",
    "BLOCKED": "Blocked",
    "REVIEW_REQUIRED": "Review Required",
}

# Trucks that may be offered forward (consolidated) loads
ELIGIBLE_FORWARD_STATUSES = {"Available", "In Transit", "Returning"}

GROUP_RECOMMENDED = "Recommended"
GROUP_HELD = "Held"
GROUP_ASSIGNED = "Assigned"

# Simulated city-level coordinates (lat, lng). City-level only - no GPS.
CITIES: dict[str, tuple[float, float]] = {
    "Coimbatore": (11.0168, 76.9558),
    "Tiruppur": (11.1085, 77.3411),
    "Salem": (11.6643, 78.1460),
    "Chennai": (13.0827, 80.2707),
    "Bengaluru": (12.9716, 77.5946),
    "Kochi": (9.9312, 76.2673),
    "Madurai": (9.9252, 78.1198),
    "Trichy": (10.7905, 78.7047),
}

# ILLUSTRATIVE rate card (INR). Not market quotations.
VEHICLE_TYPES: dict[str, dict] = {
    "Mini Truck":   {"max_weight_kg": 1500,  "max_volume_m3": 9.0,  "base_cost": 800.0,  "cost_per_km": 14.0, "reefer": False},
    "LCV":          {"max_weight_kg": 3500,  "max_volume_m3": 18.0, "base_cost": 1200.0, "cost_per_km": 18.0, "reefer": False},
    "Medium Truck": {"max_weight_kg": 9000,  "max_volume_m3": 35.0, "base_cost": 1800.0, "cost_per_km": 24.0, "reefer": False},
    "Heavy Truck":  {"max_weight_kg": 16000, "max_volume_m3": 55.0, "base_cost": 2500.0, "cost_per_km": 32.0, "reefer": False},
    "Reefer Truck": {"max_weight_kg": 6000,  "max_volume_m3": 24.0, "base_cost": 2200.0, "cost_per_km": 34.0, "reefer": True},
}

LARGEST_WEIGHT_KG = max(v["max_weight_kg"] for v in VEHICLE_TYPES.values())
LARGEST_VOLUME_M3 = max(v["max_volume_m3"] for v in VEHICLE_TYPES.values())
