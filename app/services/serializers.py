"""ORM entity / engine result -> API dict (camelCase, a superset of the Bolt frontend's types).

Shipment `status` uses the frontend's vocabulary (Available -> "Approved", held -> "Safety Review");
the canonical backend status is always available as `shipmentStatus`.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.core.constants import SAFETY_LABELS
from app.models.entities import Assignment, ConsolidationGroup, Shipment, Truck
from app.services.fleet_state import movement_info
from app.services.safety_engine import DISCLAIMER, Screening
from app.services.urgency import urgency_of
from app.utils.distance import DISTANCE_NOTE, city_coords
from app.utils.helpers import iso_z, round2, utcnow

_HELD_COMPAT = ("REVIEW_REQUIRED", "BLOCKED")


def geo(city: Optional[str], fallback: Optional[tuple] = None) -> dict:
    c = city_coords(city or "") or fallback or (0.0, 0.0)
    return {"lat": round(c[0], 5), "lng": round(c[1], 5)}


def ui_shipment_status(s: Shipment) -> str:
    if s.status == "Available":
        return "Approved"
    if s.status == "Pending":
        return "Safety Review" if s.compatibility_status in _HELD_COMPAT else "Pending"
    return s.status


def route_text(cities: list) -> str:
    out: list = []
    for c in cities:
        if c and (not out or out[-1] != c):
            out.append(c)
    return " \u2192 ".join(out)


def truck_out(t: Truck, now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    cities = list(t.route_cities or [])
    if not cities:
        cities = [c for c in (t.origin_city or t.location_name, t.destination) if c]
    here = (t.lat, t.lng)
    dest_name = t.destination or t.location_name or ""
    eta_hours = max(0.0, (t.eta - now).total_seconds() / 3600) if t.eta else 0.0
    out = {
        "id": t.id, "driver": t.driver or "", "company": t.company or "", "model": t.model or "",
        "location": {"lat": round(t.lat, 5), "lng": round(t.lng, 5)},
        "locationName": t.location_name or "", "destination": dest_name, "destinationGeo": geo(dest_name, here),
        "totalCapacityKg": t.max_weight_kg, "loadedWeightKg": round(t.loaded_weight_kg, 1),
        "remainingCapacityKg": round(max(0.0, t.max_weight_kg - t.loaded_weight_kg), 1),
        "status": t.status, "route": route_text(cities) or (t.location_name or ""),
        "speedKmh": t.speed_kmh or 0, "etaHours": round(eta_hours, 1),
        "registrationNumber": t.registration_number, "truckType": t.truck_type,
        "totalVolumeM3": t.max_volume_m3, "loadedVolumeM3": round(t.loaded_volume_m3, 2),
        "remainingVolumeM3": round(max(0.0, t.max_volume_m3 - t.loaded_volume_m3), 2),
        "returnWeightKg": t.return_weight_kg, "returnVolumeM3": t.return_volume_m3,
        "returnDestination": t.return_destination, "homeCity": t.home_city, "routeCities": list(t.route_cities or []),
        "tripStatus": t.trip_status or "", "estimatedArrival": iso_z(t.eta),
        "locationNote": "Simulated city-level position (not real GPS).",
    }
    out.update(movement_info(t))  # phase, movementState, hasCargo, emptyRun, spaceLeft*, canTakeMoreLoad, opportunity
    return out


def _urgency(s: Shipment) -> dict:
    # only open loads are urgent; delivered/assigned ones just report their slack
    return urgency_of(s)


def shipment_out(s: Shipment) -> dict:
    from app.models.cargo_rules import KNOWN_CATEGORIES  # noqa: F401  (kept for clarity of the category vocabulary)

    return {
        "id": s.id, "businessName": s.business_name, "cargoName": s.cargo_name, "category": s.category,
        "subcategory": s.subcategory, "weightKg": s.weight_kg, "volumeM3": s.volume_m3,
        "pickupLocation": s.origin, "origin": s.origin, "pickupGeo": geo(s.origin),
        "destination": s.destination, "destinationGeo": geo(s.destination),
        "pickupAt": iso_z(s.pickup_start), "pickupWindowStart": iso_z(s.pickup_start), "pickupWindowEnd": iso_z(s.pickup_end),
        "deliveryDeadline": iso_z(s.delivery_deadline),
        "handling": ", ".join(s.handling or []) or "None", "handlingRequirements": list(s.handling or []),
        "temperatureRequirements": s.temperature_req, "hazardous": bool(s.hazardous),
        "unNumber": s.un_number, "hazardClass": s.hazard_class, "packaging": s.packaging,
        "status": ui_shipment_status(s), "shipmentStatus": s.status,
        "compatibilityStatus": s.compatibility_status, "compatibilityLabel": SAFETY_LABELS.get(s.compatibility_status, s.compatibility_status),
        "compatibilityNotes": list(s.compatibility_notes or []),
        "returnLoad": bool(s.return_load), "groupId": s.group_id, "truckId": s.truck_id, "createdAt": iso_z(s.created_at),
        "urgency": _urgency(s)["level"], "slackHours": _urgency(s)["slackHours"], "urgencyNote": _urgency(s)["note"],
    }


def group_out(g: ConsolidationGroup) -> dict:
    scr = g.screening or {}
    return {
        "id": g.id, "origin": g.origin, "destination": g.destination, "destinationGeo": geo(g.destination),
        "shipmentIds": list(g.shipment_ids or []), "shipmentCount": len(g.shipment_ids or []),
        "totalWeightKg": g.total_weight_kg, "totalVolumeM3": g.total_volume_m3,
        "route": route_text(g.stops or []), "stops": list(g.stops or []),
        "distanceKm": g.distance_km, "distanceNote": DISTANCE_NOTE,
        "estimatedCost": g.shared_cost, "individualCost": g.individual_cost,
        "potentialSavings": g.savings, "savingsPct": g.savings_pct,
        "safetyStatus": SAFETY_LABELS.get(g.screening_status, g.screening_status),
        "screeningStatus": g.screening_status, "screeningReasons": list(scr.get("reasons", [])),
        "requiredActions": list(scr.get("requiredActions", [])),
        "suggestedTruckId": g.suggested_truck_id, "vehicleType": g.vehicle_type, "status": g.status,
        "reasoning": list(g.reasoning or []), "createdAt": iso_z(g.created_at),
    }


def screening_out(sc: Screening, group_id: str) -> dict:
    d = sc.to_dict()
    reasons = d["reasons"]
    clean = [r.split("] ", 1)[-1] for r in reasons]
    return {
        "groupId": group_id, "shipmentIds": d["shipmentIds"], "cargoCategories": d["categories"],
        "result": d["label"], "reason": clean[0] if len(clean) == 1 else "; ".join(clean[:3]) + (f" (+{len(clean) - 3} more)" if len(clean) > 3 else ""),
        "handlingConcerns": d["handlingConcerns"], "requiredChecks": d["requiredActions"],
        "suggestedAction": d["suggestedAction"], "compatibilityMatrix": d["matrix"],
        "status": d["status"], "reasons": reasons, "warnings": d["warnings"], "requiredActions": d["requiredActions"],
        "passes": sc.passes, "disclaimer": DISCLAIMER,
    }


def assignment_out(a: Assignment) -> dict:
    return {
        "id": a.id, "assignmentId": a.id, "kind": a.kind, "truckId": a.truck_id, "groupId": a.group_id,
        "shipmentIds": list(a.shipment_ids or []), "totalWeightKg": a.total_weight_kg, "totalVolumeM3": a.total_volume_m3,
        "screeningStatus": a.screening_status, "matchScore": a.match_score, "estimatedCost": a.estimated_cost,
        "status": a.status, "warnings": list(a.warnings or []), "safetyReview": a.safety_review, "createdAt": iso_z(a.created_at),
    }


def cost_out(g: ConsolidationGroup) -> dict:
    c = g.cost_detail or {}
    return {
        "groupId": g.id, "destination": g.destination, "individualCost": c.get("individualTotal", g.individual_cost),
        "sharedCost": c.get("sharedTotal", g.shared_cost), "savings": c.get("savings", g.savings),
        "savingsPct": c.get("savingsPct", g.savings_pct), "allocations": c.get("allocations", []),
        "distanceKm": g.distance_km, "costPerKm": c.get("costPerKm", 0.0), "perShipment": c.get("perShipment", []),
        "vehicleType": c.get("vehicleType", g.vehicle_type or ""), "sharedTrip": c.get("sharedTrip", {}),
        "allocationModel": c.get("allocationModel", {}), "disclaimer": c.get("disclaimer", ""), "distanceNote": DISTANCE_NOTE,
        "allocationCheck": {
            "sumOfShipmentAllocations": round2(sum(p["sharedCost"] for p in c.get("perShipment", []))),
            "sumOfBusinessAllocations": round2(sum(a["sharedCost"] for a in c.get("allocations", []))),
            "sharedTripTotal": c.get("sharedTotal", g.shared_cost),
        },
    }


def return_out(m: dict) -> dict:
    out = dict(m)
    out["id"] = m.get("id") or f"RM-{m['truckId']}-{m['shipmentId']}"
    out["pickupGeo"] = geo(m["pickup"])
    out["destinationGeo"] = geo(m["destination"])
    out["distanceNote"] = DISTANCE_NOTE
    return out
