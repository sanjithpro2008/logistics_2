"""Analytics + dashboard: every figure is computed from stored (simulated) data - nothing is hardcoded."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Optional

from app.models.entities import Assignment, ConsolidationGroup, ReturnMatch, Shipment, Truck
from app.services.return_matching_engine import RETURN_STATUSES, truck_return_context
from app.services.serializers import group_out, ui_shipment_status
from app.streaming.condense_adapter import get_adapter
from app.utils.helpers import iso_z, round2, utcnow

HELD = ("REVIEW_REQUIRED", "BLOCKED")
SEVERITY_BY_STATUS = {"BLOCKED": "High", "REVIEW_REQUIRED": "Medium", "CONDITIONAL": "Low"}


def _util(t: Truck) -> float:
    if t.loaded_weight_kg <= 0 and t.loaded_volume_m3 <= 0:
        return 0.0
    return round(100 * min(1.0, max(t.loaded_weight_kg / t.max_weight_kg, t.loaded_volume_m3 / t.max_volume_m3)), 1)


def _load(db) -> dict:
    ships = db.query(Shipment).order_by(Shipment.id).all()
    groups = db.query(ConsolidationGroup).order_by(ConsolidationGroup.id).all()
    return {
        "ships": [s for s in ships if s.status != "Cancelled"],
        "groups": groups,
        "good": [g for g in groups if g.status in ("Recommended", "Assigned")],
        "trucks": db.query(Truck).order_by(Truck.id).all(),
        "assignments": db.query(Assignment).order_by(Assignment.id).all(),
        "returns": db.query(ReturnMatch).all(),
    }


def _held_ids(d: dict) -> set:
    ids = {s.id for s in d["ships"] if s.compatibility_status in HELD and s.status not in ("Delivered",)}
    for g in d["groups"]:
        if g.status in ("Held", "Blocked"):
            ids |= set(g.shipment_ids or [])
    return ids


def _shipment_savings(d: dict) -> dict:
    out: dict = {}
    for g in d["good"]:
        for p in (g.cost_detail or {}).get("perShipment", []):
            out[p["shipmentId"]] = out.get(p["shipmentId"], 0.0) + p["savings"]
    return out


def _empty_return(d: dict, now: datetime) -> tuple:
    km, n = 0.0, 0
    for t in d["trucks"]:
        if t.status in RETURN_STATUSES and t.return_weight_kg <= 0:
            ctx, why = truck_return_context(t, now)
            if ctx:
                km += ctx["leg_km"]
                n += 1
    return round(km, 1), n


def core_metrics(db, now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    d = _load(db)
    ships, groups, good, trucks = d["ships"], d["groups"], d["good"], d["trucks"]
    by_status = defaultdict(int)
    for s in ships:
        by_status[s.status] += 1
    rec = [g for g in groups if g.status == "Recommended"]
    asg = [g for g in groups if g.status == "Assigned"]
    loaded = [t for t in trucks if t.loaded_weight_kg > 0 or t.loaded_volume_m3 > 0]
    util_pct = round(sum(_util(t) for t in loaded) / len(loaded), 1) if loaded else 0.0
    empty_km, empty_n = _empty_return(d, now)
    held = _held_ids(d)
    compat = defaultdict(int)
    for s in ships:
        if s.status != "Delivered":
            compat[s.compatibility_status] += 1
    ret_shipments = {r.shipment_id for r in d["returns"]}
    business_savings: dict = defaultdict(float)
    for g in good:
        for a in (g.cost_detail or {}).get("allocations", []):
            business_savings[a["businessName"]] += a["savings"]
    ind = round2(sum(g.individual_cost for g in good))
    shared = round2(sum(g.shared_cost for g in good))
    with_truck = sum(1 for g in good if g.suggested_truck_id)
    return {
        "totalShipments": len(ships), "availableShipments": by_status["Available"], "consolidatedShipments": by_status["Consolidated"],
        "assignedShipments": by_status["Assigned"], "shipmentsByStatus": dict(by_status),
        "activeTrucks": sum(1 for t in trucks if t.status != "Available"), "availableTrucks": sum(1 for t in trucks if t.status == "Available"),
        "assignedTrucks": len({a.truck_id for a in d["assignments"] if a.status in ("Confirmed", "In Transit")}), "totalTrucks": len(trucks),
        "consolidatedTrips": len(good), "recommendedGroups": len(rec), "assignedGroups": len(asg),
        "heldGroups": sum(1 for g in groups if g.status == "Held"), "blockedGroups": sum(1 for g in groups if g.status == "Blocked"),
        "returnLoadsMatched": len(ret_shipments), "returnLoadsAssigned": sum(1 for r in d["returns"] if r.status == "Assigned"),
        "successfulMatches": sum(1 for a in d["assignments"] if a.status != "Cancelled"),
        "estimatedSavings": round2(sum(g.savings for g in good)), "potentialSavings": round2(sum(g.savings for g in rec)),
        "confirmedSavings": round2(sum(g.savings for g in asg)),
        "estimatedIndividualCosts": ind, "consolidatedCosts": shared,
        "savingsPct": round(100 * (ind - shared) / ind, 1) if ind else 0.0,
        "capacityUtilizationPct": util_pct, "emptyReturnOpportunities": empty_n, "emptyReturnDistanceKm": empty_km,
        "safetyHolds": len(held), "conditionalScreenings": compat["CONDITIONAL"], "blockedLoads": compat["BLOCKED"],
        "reviewRequiredLoads": compat["REVIEW_REQUIRED"],
        "averageSavingsPerBusiness": round2(sum(business_savings.values()) / len(business_savings)) if business_savings else 0.0,
        "truckMatchingSuccessRatePct": round(100 * with_truck / len(good), 1) if good else 0.0,
    }


def analytics(db, now: Optional[datetime] = None) -> dict:
    m = core_metrics(db, now)
    d = _load(db)
    sav = _shipment_savings(d)
    month: dict = {}
    day: dict = {}
    for s in d["ships"]:
        key = (s.pickup_start.year, s.pickup_start.month)
        e = month.setdefault(key, {"month": s.pickup_start.strftime("%b %Y"), "shipments": 0, "savings": 0.0})
        e["shipments"] += 1
        e["savings"] += sav.get(s.id, 0.0)
        dk = s.pickup_start.date()
        f = day.setdefault(dk, {"day": s.pickup_start.strftime("%d %b"), "shipments": 0, "savings": 0.0})
        f["shipments"] += 1
        f["savings"] += sav.get(s.id, 0.0)
    by_cat: dict = defaultdict(float)
    for g in d["good"]:
        for p in (g.cost_detail or {}).get("perShipment", []):
            by_cat[p["category"]] += p["savings"]
    return {
        **m,
        "monthlyTrend": [{**v, "savings": round2(v["savings"])} for _, v in sorted(month.items())],
        "dailyTrend": [{**v, "savings": round2(v["savings"])} for _, v in sorted(day.items())],
        "utilizationByTruck": sorted(({"truckId": t.id, "utilization": _util(t)} for t in d["trucks"]), key=lambda x: (-x["utilization"], x["truckId"])),
        "savingsByCategory": sorted(({"category": c, "savings": round2(v)} for c, v in by_cat.items()), key=lambda x: -x["savings"]),
        "notes": "All figures are computed from stored simulated data using an illustrative cost model; they are estimates, not market quotes.",
    }


def cost_analytics(db) -> dict:
    d = _load(db)
    m = core_metrics(db)
    return {
        "totalIndividualCost": m["estimatedIndividualCosts"], "totalConsolidatedCost": m["consolidatedCosts"], "totalSavings": m["estimatedSavings"],
        "savingsPct": m["savingsPct"], "potentialSavings": m["potentialSavings"], "confirmedSavings": m["confirmedSavings"],
        "groups": [{"groupId": g.id, "status": g.status, "individualCost": g.individual_cost, "sharedCost": g.shared_cost, "savings": g.savings,
                    "savingsPct": g.savings_pct, "vehicleType": g.vehicle_type} for g in d["good"]],
        "disclaimer": "Illustrative estimates from a configurable rate card; not real market quotations.",
    }


def utilization_analytics(db) -> dict:
    d = _load(db)
    m = core_metrics(db)
    by_status = defaultdict(int)
    for t in d["trucks"]:
        by_status[t.status] += 1
    return {
        "averageUtilizationPct": m["capacityUtilizationPct"], "fleetByStatus": dict(by_status), "emptyReturnOpportunities": m["emptyReturnOpportunities"],
        "emptyReturnDistanceKm": m["emptyReturnDistanceKm"],
        "trucks": [{"truckId": t.id, "truckType": t.truck_type, "status": t.status, "loadedWeightKg": t.loaded_weight_kg, "maxWeightKg": t.max_weight_kg,
                    "loadedVolumeM3": t.loaded_volume_m3, "maxVolumeM3": t.max_volume_m3,
                    "weightUtilizationPct": round(100 * t.loaded_weight_kg / t.max_weight_kg, 1),
                    "volumeUtilizationPct": round(100 * t.loaded_volume_m3 / t.max_volume_m3, 1), "utilization": _util(t)} for t in d["trucks"]],
    }


def safety_analytics(db) -> dict:
    d = _load(db)
    m = core_metrics(db)
    counts = defaultdict(int)
    for s in d["ships"]:
        counts[s.compatibility_status] += 1
    return {
        "shipmentsByScreeningStatus": dict(counts), "safetyHolds": m["safetyHolds"], "conditionalScreenings": m["conditionalScreenings"],
        "blockedLoads": m["blockedLoads"], "reviewRequiredLoads": m["reviewRequiredLoads"], "heldGroups": m["heldGroups"], "blockedGroups": m["blockedGroups"],
        "holds": [{"shipmentId": s.id, "cargoName": s.cargo_name, "category": s.category, "status": s.compatibility_status,
                   "reasons": [r.split("] ", 1)[-1] for r in (s.compatibility_notes or [])]} for s in d["ships"] if s.compatibility_status in HELD],
        "disclaimer": "Preliminary prototype screening only; not dangerous-goods certification.",
    }


def dashboard(db, now: Optional[datetime] = None) -> dict:
    m = core_metrics(db, now)
    d = _load(db)
    ships_desc = sorted(d["ships"], key=lambda s: s.id, reverse=True)
    rec = sorted((g for g in d["groups"] if g.status == "Recommended"), key=lambda g: -g.savings)
    asg_by_id = {g.id: g for g in d["groups"]}
    ship_by_id = {s.id: s for s in d["ships"]}
    recent = sorted(d["assignments"], key=lambda a: a.id, reverse=True)[:5]
    alerts = []
    for s in sorted((s for s in d["ships"] if s.compatibility_status != "APPROVED_FOR_REVIEW" and s.status != "Delivered"),
                    key=lambda s: ({"BLOCKED": 0, "REVIEW_REQUIRED": 1, "CONDITIONAL": 2}.get(s.compatibility_status, 3), s.id))[:8]:
        notes = [r.split("] ", 1)[-1] for r in (s.compatibility_notes or [])]
        alerts.append({"shipmentId": s.id, "cargoName": s.cargo_name, "category": s.category, "concern": notes[0] if notes else s.compatibility_status,
                       "severity": SEVERITY_BY_STATUS.get(s.compatibility_status, "Low"), "status": s.compatibility_status})
    loaded = sorted((t for t in d["trucks"] if t.loaded_weight_kg > 0), key=lambda t: (-_util(t), t.id))[:10]
    matches = []
    for a in recent:
        g = asg_by_id.get(a.group_id) if a.group_id else None
        dest = g.destination if g else (ship_by_id[a.shipment_ids[0]].destination if a.shipment_ids and a.shipment_ids[0] in ship_by_id else "")
        matches.append({"truckId": a.truck_id, "groupId": a.group_id or (a.shipment_ids[0] if a.shipment_ids else ""), "destination": dest,
                        "score": a.match_score, "assignedAt": iso_z(a.created_at), "kind": a.kind})
    return {
        "metrics": {
            "activeTrucks": m["activeTrucks"], "availableLoads": m["availableShipments"], "combinedTrips": m["consolidatedTrips"],
            "returnLoadsFound": m["returnLoadsMatched"], "loadsRequiringSafetyReview": m["reviewRequiredLoads"] + m["blockedLoads"],
            "estimatedSavings": m["estimatedSavings"],
            "availableTrucks": m["availableTrucks"], "assignedTrucks": m["assignedTrucks"], "totalShipments": m["totalShipments"],
            "capacityUtilizationPct": m["capacityUtilizationPct"], "emptyReturnOpportunities": m["emptyReturnOpportunities"],
            "emptyReturnDistanceKm": m["emptyReturnDistanceKm"], "conditionalScreenings": m["conditionalScreenings"], "blockedLoads": m["blockedLoads"],
            "estimatedIndividualCosts": m["estimatedIndividualCosts"], "consolidatedCosts": m["consolidatedCosts"], "successfulMatches": m["successfulMatches"],
        },
        "recentShipments": [{"id": s.id, "businessName": s.business_name, "cargoName": s.cargo_name, "destination": s.destination,
                             "status": ui_shipment_status(s), "createdAt": iso_z(s.created_at)} for s in ships_desc[:8]],
        "recommendedCombinations": [group_out(g) for g in rec[:4]],
        "recentMatches": matches,
        "safetyAlerts": alerts,
        "costComparison": [{"name": g.id, "individual": g.individual_cost, "combined": g.shared_cost} for g in rec[:6]],
        "capacityUtilization": [{"name": t.id, "utilization": _util(t)} for t in loaded],
        "streaming": get_adapter().status(),
        "dataNote": "Simulated data and estimated costs/distances (illustrative prototype model).",
    }
