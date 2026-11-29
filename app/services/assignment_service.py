"""Truck assignment (forward groups and return loads).

Every validation runs BEFORE any state is mutated, so a failed request changes nothing. The safety
screen is re-run on the current stored shipments (plus cargo already assigned to the same truck),
so a stale 'Recommended' group can never be assigned if it no longer passes screening.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.core.constants import ELIGIBLE_FORWARD_STATUSES
from app.core.errors import APIError, conflict, not_found, unprocessable
from app.models.entities import Assignment, ConsolidationGroup, ReturnMatch, Shipment, Truck
from app.services.cost_engine import group_cost
from app.services.return_matching_engine import evaluate_return, existing_return_shipments, truck_return_context
from app.services.safety_engine import screen
from app.services.shipment_service import OPEN_GROUP_STATUSES, release_groups_containing
from app.services.truck_matching_engine import build_ctx, evaluate_truck
from app.streaming import event_producer as ev
from app.utils.helpers import iso_z, next_id, utcnow
from app.utils.routing import plan_route

ACTIVE_ASSIGNMENT = ("Confirmed", "In Transit")


def _ship_or_404(db, sid: str) -> Shipment:
    s = db.get(Shipment, sid)
    if not s:
        raise not_found("Shipment", sid)
    return s


def _dt(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value.rstrip("Z")) if value else None


def existing_forward_shipments(db, truck_id: str) -> list:
    ids: list = []
    for a in db.query(Assignment).filter(Assignment.truck_id == truck_id, Assignment.kind == "forward", Assignment.status.in_(ACTIVE_ASSIGNMENT)).all():
        ids += a.shipment_ids or []
    return [x for x in (db.get(Shipment, i) for i in ids) if x and x.status in ("Assigned", "In Transit")]


def _safety_error(sc, truck_id: str) -> APIError:
    code = "SAFETY_BLOCKED" if sc.status.value == "BLOCKED" else "SAFETY_REVIEW_REQUIRED"
    return conflict(code, f"Safety screening is {sc.status.value} for this load on truck {truck_id}: {sc.reasons[0].split('] ', 1)[-1] if sc.reasons else ''} "
                          "Resolve the required actions before assigning.", sc.to_dict())


def assign_truck(db, truck_id: str, group_id: Optional[str] = None, shipment_ids: Optional[list] = None,
                 now: Optional[datetime] = None) -> tuple:
    """Assign a truck to a consolidation group (or an ad-hoc list of Available shipments).

    Returns (Assignment, match_dict). Raises APIError (404/409/422) with a clear message on any failure."""
    now = now or utcnow()
    group: Optional[ConsolidationGroup] = None
    if group_id:
        group = db.get(ConsolidationGroup, group_id)
        if not group:
            raise not_found("Consolidation group", group_id)
        if group.status == "Assigned":
            raise conflict("GROUP_ALREADY_ASSIGNED", f"Group {group.id} is already assigned to truck {group.suggested_truck_id}.")
        ships = [_ship_or_404(db, i) for i in group.shipment_ids or []]
        ok_status = ("Consolidated", "Available")
    else:
        ids = list(dict.fromkeys(shipment_ids or []))
        ships = [_ship_or_404(db, i) for i in ids]
        ok_status = ("Available",)
    if not ships:
        raise unprocessable("EMPTY_GROUP", "There are no shipments to assign.")

    # --- shipment availability / duplicate-assignment guard
    for s in ships:
        if s.status in ("Assigned", "In Transit", "Delivered"):
            raise conflict("SHIPMENT_ALREADY_ASSIGNED", f"Shipment {s.id} is already {s.status}" + (f" on truck {s.truck_id}" if s.truck_id else "") + ".")
        if s.status not in ok_status:
            raise conflict("SHIPMENT_NOT_AVAILABLE", f"Shipment {s.id} is '{s.status}' and cannot be assigned.")
        if group is None and s.group_id:
            raise conflict("SHIPMENT_IN_GROUP", f"Shipment {s.id} already belongs to group {s.group_id}; assign that group instead.")
        if group is not None and s.group_id not in (None, group.id):
            raise conflict("SHIPMENT_IN_OTHER_GROUP", f"Shipment {s.id} belongs to group {s.group_id}.")

    # --- truck availability
    truck = db.get(Truck, truck_id)
    if not truck:
        raise not_found("Truck", truck_id)
    if truck.status not in ELIGIBLE_FORWARD_STATUSES:
        raise conflict("TRUCK_NOT_AVAILABLE", f"Truck {truck.id} is '{truck.status}' and cannot take new loads (eligible: {', '.join(sorted(ELIGIBLE_FORWARD_STATUSES))}).")

    # --- capacity (weight AND volume)
    tw, tv = sum(s.weight_kg for s in ships), sum(s.volume_m3 for s in ships)
    free_w, free_v = truck.max_weight_kg - truck.loaded_weight_kg, truck.max_volume_m3 - truck.loaded_volume_m3
    if tw > free_w + 1e-6:
        raise unprocessable("CAPACITY_EXCEEDED", f"Weight {tw:.0f} kg exceeds truck {truck.id}'s free capacity of {free_w:.0f} kg.")
    if tv > free_v + 1e-6:
        raise unprocessable("CAPACITY_EXCEEDED", f"Volume {tv:.1f} m3 exceeds truck {truck.id}'s free volume of {free_v:.1f} m3.")

    # --- safety re-screen on CURRENT data, together with cargo already on this truck
    sc = screen(existing_forward_shipments(db, truck.id) + ships)
    if not sc.passes:
        raise _safety_error(sc, truck.id)

    # --- route / timing feasibility (same hard constraints as matching)
    match, why = evaluate_truck(truck, build_ctx(ships, now))
    if why:
        raise unprocessable("TRUCK_INFEASIBLE", f"Truck {truck.id} cannot take this load: {why}.")

    # --- apply (single transaction)
    try:
        plan = plan_route(ships)
        stops = [c for i, (c, _) in enumerate(plan["stops"]) if i == 0 or plan["stops"][i - 1][0] != c]
        ship_ids = [s.id for s in ships]
        if group is None:
            gid = next_id("GRP-", [r[0] for r in db.query(ConsolidationGroup.id).all()])
            costs = group_cost(ships, plan["total_km"], truck.truck_type)
            group = ConsolidationGroup(
                id=gid, shipment_ids=ship_ids, origin=plan["first"], destination=plan["last"], stops=stops,
                total_weight_kg=tw, total_volume_m3=round(tv, 2), distance_km=plan["total_km"], screening_status=sc.status.value,
                screening=sc.to_dict(), shared_cost=costs["sharedTotal"], individual_cost=costs["individualTotal"],
                savings=costs["savings"], savings_pct=costs["savingsPct"], vehicle_type=truck.truck_type, status="Assigned",
                reasoning=["Ad-hoc group created from operator-selected shipments at assignment time."], cost_detail=costs,
            )
            db.add(group)
        else:
            # free shipments held by OTHER open groups that overlap this one
            for og in db.query(ConsolidationGroup).filter(ConsolidationGroup.status.in_(OPEN_GROUP_STATUSES), ConsolidationGroup.id != group.id).all():
                if set(ship_ids) & set(og.shipment_ids or []):
                    for sid in og.shipment_ids or []:
                        m = db.get(Shipment, sid)
                        if m and m.status == "Consolidated" and m.id not in ship_ids:
                            m.status, m.group_id = "Available", None
                    db.delete(og)
            group.status, group.screening_status, group.screening = "Assigned", sc.status.value, sc.to_dict()
        group.suggested_truck_id = truck.id
        for s in ships:
            s.status, s.truck_id, s.group_id = "Assigned", truck.id, group.id

        was_available = truck.status == "Available"
        truck.loaded_weight_kg = round(truck.loaded_weight_kg + tw, 2)
        truck.loaded_volume_m3 = round(truck.loaded_volume_m3 + tv, 3)
        if was_available:
            truck.status = "Loading"
            truck.origin_city = plan["first"]
            truck.destination = plan["last"]
            truck.route_cities = stops
            truck.return_destination = truck.home_city or truck.return_destination
            truck.eta = _dt(match["estimatedArrival"])
            truck.trip_status = f"Assigned {group.id}: heading to {plan['first']} for pickup"
        else:
            truck.trip_status = f"{truck.trip_status or 'En route'} | + {group.id} on route"
        a = Assignment(
            id=next_id("ASG-", [r[0] for r in db.query(Assignment.id).all()], width=4, start=5001), kind="forward", truck_id=truck.id,
            group_id=group.id, shipment_ids=ship_ids, total_weight_kg=tw, total_volume_m3=round(tv, 2), screening_status=sc.status.value,
            match_score=match["matchingScore"], estimated_cost=match["estimatedCost"], status="Confirmed",
            safety_review={"status": sc.status.value, "reasons": sc.reasons, "requiredActions": sc.required_actions},
            warnings=sc.reasons if sc.status.value == "CONDITIONAL" else [],
        )
        db.add(a)
        db.flush()
        ev.publish(db, ev.TRUCK_ASSIGNED, {"assignmentId": a.id, "truckId": truck.id, "groupId": group.id, "shipmentIds": ship_ids, "score": a.match_score})
        for s in ships:
            ev.publish(db, ev.SHIPMENT_UPDATED, {"shipmentId": s.id, "status": "Assigned", "truckId": truck.id, "groupId": group.id})
        ev.publish(db, ev.TRUCK_STATUS_CHANGED, {
            "truckId": truck.id, "status": truck.status, "tripStatus": truck.trip_status, "loadedWeightKg": truck.loaded_weight_kg,
            "loadedVolumeM3": truck.loaded_volume_m3,
        })
        db.commit()
        return a, match
    except Exception:
        db.rollback()
        raise


def assign_return_load(db, truck_id: str, shipment_id: str, now: Optional[datetime] = None) -> tuple:
    """Book an Available shipment onto a truck's RETURN leg (same safety rules as forward cargo)."""
    now = now or utcnow()
    truck = db.get(Truck, truck_id)
    if not truck:
        raise not_found("Truck", truck_id)
    s = _ship_or_404(db, shipment_id)
    if s.status in ("Assigned", "In Transit", "Delivered"):
        raise conflict("SHIPMENT_ALREADY_ASSIGNED", f"Shipment {s.id} is already {s.status}.")
    if s.status != "Available":
        raise conflict("SHIPMENT_NOT_AVAILABLE", f"Shipment {s.id} is '{s.status}' and cannot be assigned.")
    ctx, why = truck_return_context(truck, now)
    if why:
        raise conflict("TRUCK_NOT_RETURN_ELIGIBLE", f"Truck {truck.id}: {why}.")
    existing = existing_return_shipments(db, truck.id)
    m, why = evaluate_return(truck, s, ctx, existing)
    if why:
        if why.startswith("safety screening"):
            sc = screen(list(existing) + [s])
            raise _safety_error(sc, truck.id)
        code = "CAPACITY_EXCEEDED" if "capacity" in why else "RETURN_MATCH_INFEASIBLE"
        raise unprocessable(code, f"Shipment {s.id} cannot ride truck {truck.id}'s return leg: {why}.")
    sc = screen(list(existing) + [s])
    try:
        release_groups_containing(db, [s.id])
        s.status, s.truck_id, s.group_id = "Assigned", truck.id, None
        truck.return_weight_kg = round(truck.return_weight_kg + s.weight_kg, 2)
        truck.return_volume_m3 = round(truck.return_volume_m3 + s.volume_m3, 3)
        truck.trip_status = f"{truck.trip_status or 'Trip'} | return load {s.id} booked"
        a = Assignment(
            id=next_id("ASG-", [r[0] for r in db.query(Assignment.id).all()], width=4, start=5001), kind="return", truck_id=truck.id,
            group_id=None, shipment_ids=[s.id], total_weight_kg=s.weight_kg, total_volume_m3=s.volume_m3, screening_status=sc.status.value,
            match_score=m["matchingScore"], estimated_cost=m["estimatedAdditionalCost"], status="Confirmed",
            safety_review={"status": sc.status.value, "reasons": sc.reasons, "requiredActions": sc.required_actions},
            warnings=sc.reasons if sc.status.value == "CONDITIONAL" else [],
        )
        db.add(a)
        for rm in db.query(ReturnMatch).filter(ReturnMatch.shipment_id == s.id).all():
            if rm.truck_id == truck.id:
                rm.status = "Assigned"
            else:
                db.delete(rm)
        db.flush()
        ev.publish(db, ev.TRUCK_ASSIGNED, {"assignmentId": a.id, "truckId": truck.id, "shipmentIds": [s.id], "kind": "return", "score": a.match_score})
        ev.publish(db, ev.SHIPMENT_UPDATED, {"shipmentId": s.id, "status": "Assigned", "truckId": truck.id, "groupId": None})
        ev.publish(db, ev.TRUCK_STATUS_CHANGED, {"truckId": truck.id, "returnWeightKg": truck.return_weight_kg, "returnVolumeM3": truck.return_volume_m3,
                                                 "tripStatus": truck.trip_status})
        db.commit()
        return a, m
    except Exception:
        db.rollback()
        raise
