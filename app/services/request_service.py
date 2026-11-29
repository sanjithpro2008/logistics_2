"""Public requests and the admin decision on them.

A customer (or vehicle owner) only ever REQUESTS. Nothing touches the fleet until an admin decides, and every approval goes
through the same assignment / truck-creation code the admin console already uses - so the safety re-screen, capacity,
route and timing checks cannot be bypassed.

Shipment requests keep their Shipment row in status 'Requested': it is screened on creation (so the admin sees the safety
result) but, because the queues only look at Available / Consolidated loads, it is invisible to consolidation, auto-assign
and the load queue until it is approved.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from app.core.constants import SAFETY_LABELS, VEHICLE_TYPES
from app.core.errors import APIError, conflict, not_found, unprocessable
from app.models.entities import ServiceRequest, Shipment, Truck
from app.schemas.requests import ShipmentRequestCreate, TruckRequestCreate
from app.schemas.truck import TruckCreate
from app.services import admin_service, fleet_service
from app.services.fleet_state import movement_info
from app.services.serializers import shipment_out
from app.services.shipment_service import cancel_shipment, finalize_screening, next_shipment_id
from app.services.urgency import urgency_of
from app.utils.helpers import iso_z, next_id, utcnow

MAX_OPEN_PER_OWNER = 10  # crude spam guard while there are no user accounts
STATUSES = ("pending", "approved", "rejected", "cancelled")
KINDS = ("shipment", "truck")


# --------------------------------------------------------------------------- helpers
def _norm_reg(value: Optional[str]) -> str:
    return re.sub(r"[\s\-]+", "", value or "").upper()


def _next_request_id(db) -> str:
    return next_id("REQ-", [r[0] for r in db.query(ServiceRequest.id).all()], width=4, start=1001)


def _guard_owner(db, token: str) -> None:
    open_now = db.query(ServiceRequest).filter(ServiceRequest.owner_token == token, ServiceRequest.status == "Pending").count()
    if open_now >= MAX_OPEN_PER_OWNER:
        raise conflict("TOO_MANY_OPEN_REQUESTS",
                       f"You already have {open_now} requests waiting for the admin. Wait for a decision or cancel one before sending more.")


def _taken_registrations(db, include_pending: bool = True) -> set:
    taken = {_norm_reg(r[0]) for r in db.query(Truck.registration_number).all()}
    if include_pending:
        for r in db.query(ServiceRequest).filter(ServiceRequest.kind == "truck", ServiceRequest.status == "Pending").all():
            taken.add(_norm_reg((r.payload or {}).get("registrationNumber")))
    return taken


def _get(db, request_id: str) -> ServiceRequest:
    r = db.get(ServiceRequest, request_id)
    if not r:
        raise not_found("Request", request_id)
    return r


def _close(r: ServiceRequest, status: str, decision: str, note: str) -> None:
    r.status, r.decision, r.admin_note, r.decided_at = status, decision, (note or "").strip()[:300], utcnow()


def request_message(r: ServiceRequest) -> str:
    """Plain-language outcome shown to the requester."""
    note = f" Admin note: {r.admin_note}" if r.admin_note else ""
    if r.status == "Pending":
        return "Waiting for the admin to review it."
    if r.status == "Cancelled":
        return "You cancelled this request."
    if r.status == "Rejected":
        return "Rejected by the admin." + (f" Reason: {r.admin_note}" if r.admin_note else "")
    if r.kind == "truck":
        return f"Approved. Your vehicle is registered as {r.truck_id} and is now visible on the map." + note
    if r.decision == "alternate":
        return f"Approved with a different truck: the admin assigned {r.truck_id} instead of {r.requested_truck_id}, a better fit for your route." + note
    return f"Approved. Truck {r.truck_id} has been assigned to your shipment." + note


def request_out(r: ServiceRequest) -> dict:
    return {
        "id": r.id, "kind": r.kind, "status": r.status, "decision": r.decision, "requesterName": r.requester_name, "contact": r.contact,
        "note": r.note or "", "summary": r.summary or "", "payload": r.payload or {}, "shipmentId": r.shipment_id,
        "requestedTruckId": r.requested_truck_id, "truckId": r.truck_id, "assignmentId": r.assignment_id, "adminNote": r.admin_note or "",
        "message": request_message(r), "createdAt": iso_z(r.created_at), "decidedAt": iso_z(r.decided_at),
    }


# --------------------------------------------------------------------------- user side
def create_shipment_request(db, body: ShipmentRequestCreate) -> ServiceRequest:
    _guard_owner(db, body.owner_token)
    requested = None
    if body.requested_truck_id:
        requested = db.get(Truck, body.requested_truck_id)
        if not requested:
            raise not_found("Truck", body.requested_truck_id)
        if not movement_info(requested)["canTakeMoreLoad"]:
            raise conflict("TRUCK_NOT_AVAILABLE", f"Truck {requested.id} is no longer available. Pick another truck, or let the admin choose one.")
    s = Shipment(id=next_shipment_id(db), status="Requested", **body.to_fields())
    finalize_screening(s)  # records the safety result; the status stays 'Requested' so no queue picks it up
    db.add(s)
    db.flush()
    r = ServiceRequest(
        id=_next_request_id(db), kind="shipment", status="Pending", owner_token=body.owner_token, requester_name=body.business_name.strip(),
        contact=body.contact.strip(), note=body.note.strip(), shipment_id=s.id, requested_truck_id=requested.id if requested else None,
        summary=f"{s.cargo_name}: {s.origin} \u2192 {s.destination}, {s.weight_kg:,.0f} kg",
        payload={"cargoName": s.cargo_name, "category": s.category, "weightKg": s.weight_kg, "volumeM3": s.volume_m3, "origin": s.origin,
                 "destination": s.destination, "pickupWindowStart": iso_z(s.pickup_start), "deliveryDeadline": iso_z(s.delivery_deadline)},
    )
    db.add(r)
    db.commit()
    return r


def create_truck_request(db, body: TruckRequestCreate) -> ServiceRequest:
    _guard_owner(db, body.owner_token)
    reg = body.registration_number.strip().upper()
    if _norm_reg(reg) in _taken_registrations(db):
        raise conflict("DUPLICATE_REGISTRATION", f"A vehicle with registration {reg} is already registered or waiting for approval.")
    payload = body.model_dump(mode="json", by_alias=True, exclude={"owner_token", "owner_name", "contact", "note"})
    payload["registrationNumber"] = reg
    r = ServiceRequest(
        id=_next_request_id(db), kind="truck", status="Pending", owner_token=body.owner_token, requester_name=body.owner_name.strip(),
        contact=body.contact.strip(), note=body.note.strip(), summary=f"{body.truck_type} {reg} in {body.location_name}", payload=payload,
    )
    db.add(r)
    db.commit()
    return r


def list_for_owner(db, token: str) -> list:
    rows = db.query(ServiceRequest).filter(ServiceRequest.owner_token == token).order_by(ServiceRequest.created_at.desc(), ServiceRequest.id.desc()).all()
    return [request_out(r) for r in rows]


def cancel_request(db, request_id: str, token: str) -> ServiceRequest:
    r = _get(db, request_id)
    if r.owner_token != token:
        raise not_found("Request", request_id)  # never reveal that someone else's request exists
    if r.status != "Pending":
        raise conflict("REQUEST_ALREADY_DECIDED", f"Request {r.id} is already {r.status.lower()} and can no longer be cancelled.")
    if r.kind == "shipment" and r.shipment_id:
        s = db.get(Shipment, r.shipment_id)
        if s and s.status == "Requested":
            cancel_shipment(db, s)
    r.status, r.decision, r.decided_at = "Cancelled", None, utcnow()
    db.commit()
    return r


# --------------------------------------------------------------------------- admin side
def list_requests(db, status: Optional[str] = None, kind: Optional[str] = None, now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    wanted_status = (status or "").strip().lower()
    wanted_kind = (kind or "").strip().lower()
    if wanted_status and wanted_status != "all" and wanted_status not in STATUSES:
        raise unprocessable("INVALID_STATUS", f"status must be all, {', '.join(STATUSES)}.")
    if wanted_kind and wanted_kind not in KINDS:
        raise unprocessable("INVALID_KIND", f"kind must be {' or '.join(KINDS)}.")
    rows = db.query(ServiceRequest).all()
    counts = {k: 0 for k in STATUSES}
    for r in rows:
        counts[r.status.lower()] = counts.get(r.status.lower(), 0) + 1
    counts["total"] = len(rows)
    rows = [r for r in rows if (not wanted_status or wanted_status == "all" or r.status.lower() == wanted_status) and (not wanted_kind or r.kind == wanted_kind)]
    pending = sorted((r for r in rows if r.status == "Pending"), key=lambda r: (r.created_at, r.id))  # oldest first
    done = sorted((r for r in rows if r.status != "Pending"), key=lambda r: (r.decided_at or r.created_at, r.id), reverse=True)
    out = []
    for r in pending + done:
        row = request_out(r)
        if r.kind == "shipment" and r.shipment_id:
            s = db.get(Shipment, r.shipment_id)
            if s:
                row["safety"] = SAFETY_LABELS.get(s.compatibility_status, s.compatibility_status)
                if r.status == "Pending":
                    u = urgency_of(s, now)
                    row["urgency"] = {"level": u["level"], "note": u["note"]}
        out.append(row)
    return {"counts": counts, "requests": out}


def _efficiency(requested_asked: bool, requested: Optional[dict], best: Optional[dict]) -> str:
    if best is None:
        return "No truck can take this load right now (capacity, route, timing or truck status)."
    if not requested_asked:
        return f"The customer did not pick a truck. {best['truckId']} is the best fit right now."
    if requested is None:
        return f"The requested truck cannot take this load right now. {best['truckId']} is the best available option."
    if best["truckId"] == requested["truckId"]:
        return "The requested truck is also the most efficient option."
    parts = []
    saving = requested["estimatedCost"] - best["estimatedCost"]
    if saving > 0.5:
        parts.append(f"\u20b9{saving:,.0f} cheaper")
    less_km = requested["extraKm"] - best["extraKm"]
    if less_km > 0.5:
        parts.append(f"{less_km:,.0f} km less detour")
    if parts:
        return f"{best['truckId']} is more efficient than the requested truck: " + " and ".join(parts) + "."
    return f"{best['truckId']} scores higher on route and timing fit than the requested truck."


def request_detail(db, request_id: str, now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    r = _get(db, request_id)
    out: dict = {"request": request_out(r)}
    if r.kind == "truck":
        spec = VEHICLE_TYPES.get((r.payload or {}).get("truckType"), {})
        out["vehicle"] = {**(r.payload or {}), "specMaxWeightKg": spec.get("max_weight_kg"), "specMaxVolumeM3": spec.get("max_volume_m3")}
        return out
    s = db.get(Shipment, r.shipment_id) if r.shipment_id else None
    out["shipment"] = shipment_out(s) if s else None
    if s is None or r.status != "Pending":
        return out
    res = admin_service.suggest_for_load(db, s, now, limit=50)
    sugg = res["suggestions"]
    best = sugg[0] if sugg else None
    requested = next((x for x in sugg if x["truckId"] == r.requested_truck_id), None) if r.requested_truck_id else None
    for x in sugg:
        x["isRequested"] = x["truckId"] == r.requested_truck_id
        x["isBest"] = best is not None and x["truckId"] == best["truckId"]
    shown = sugg[:8]
    if requested is not None and requested not in shown:
        shown.append(requested)
    out.update({
        "blocked": res["blocked"], "message": res["message"], "suggestions": shown, "best": best,
        "requestedTruck": None if not r.requested_truck_id else {"truckId": r.requested_truck_id, "feasible": requested is not None, "suggestion": requested},
        "efficiency": "" if res["blocked"] else _efficiency(bool(r.requested_truck_id), requested, best),
    })
    return out


def decide(db, request_id: str, action: str, truck_id: Optional[str] = None, note: str = "", now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    r = _get(db, request_id)
    if r.status != "Pending":
        raise conflict("REQUEST_ALREADY_DECIDED", f"Request {r.id} is already {r.status.lower()}.")
    if r.kind == "truck":
        return _decide_truck(db, r, action, note)
    return _decide_shipment(db, r, action, truck_id, note, now)


def _decide_truck(db, r: ServiceRequest, action: str, note: str) -> dict:
    if action == "alternate":
        raise unprocessable("NOT_APPLICABLE", "Alternate trucks only apply to shipment requests. Approve or reject this registration.")
    if action == "reject":
        _close(r, "Rejected", "rejected", note)
        db.commit()
        return {"success": True, "request": request_out(r), "message": f"Registration {r.id} rejected."}
    body = TruckCreate.model_validate(r.payload or {})
    if _norm_reg(body.registration_number) in _taken_registrations(db, include_pending=False):
        raise conflict("DUPLICATE_REGISTRATION", f"A vehicle with registration {body.registration_number} is already in the fleet.")
    t = fleet_service.create_truck_record(db, body)
    r.truck_id = t.id
    _close(r, "Approved", "approved", note)
    db.commit()
    return {"success": True, "request": request_out(r), "message": f"Vehicle approved and added to the fleet as {t.id}."}


def _decide_shipment(db, r: ServiceRequest, action: str, truck_id: Optional[str], note: str, now: datetime) -> dict:
    s = db.get(Shipment, r.shipment_id) if r.shipment_id else None
    if s is None:
        raise not_found("Shipment", r.shipment_id or "(none)")
    if s.status != "Requested":
        raise conflict("SHIPMENT_NOT_AVAILABLE", f"Shipment {s.id} is '{s.status}' and cannot be decided any more.")

    if action == "reject":
        cancel_shipment(db, s)
        _close(r, "Rejected", "rejected", note)
        db.commit()
        return {"success": True, "request": request_out(r), "message": f"Request {r.id} rejected."}

    if action == "approve":
        if not r.requested_truck_id:
            raise unprocessable("NO_TRUCK_REQUESTED", "The customer did not pick a truck. Choose one of the suggested trucks and assign it instead.")
        if truck_id and truck_id != r.requested_truck_id:
            raise unprocessable("USE_ALTERNATE", "To give the load to a different truck, use the alternate action.")
        chosen, decision = r.requested_truck_id, "accepted"
    else:  # alternate
        if not truck_id:
            raise unprocessable("TRUCK_REQUIRED", "Pick the truck to assign.")
        if truck_id == r.requested_truck_id:
            raise unprocessable("SAME_TRUCK", "That is the truck the customer asked for - accept the request instead.")
        chosen, decision = truck_id, ("alternate" if r.requested_truck_id else "assigned")

    # Release the load into the normal pipeline, then assign it with the same checks as the admin console.
    # If anything is refused the transaction is rolled back and the request stays Pending.
    s.status = "Available"
    try:
        result = admin_service.assign_load(db, chosen, s.id, None, now)
    except APIError:
        db.rollback()
        raise
    r.truck_id = chosen
    r.assignment_id = result["assignment"]["id"]
    _close(r, "Approved", decision, note)
    db.commit()
    verb = "assigned" if decision != "alternate" else f"assigned instead of {r.requested_truck_id}"
    return {"success": True, "request": request_out(r), "assignment": result["assignment"],
            "message": f"Request {r.id} approved: truck {chosen} {verb}."}
