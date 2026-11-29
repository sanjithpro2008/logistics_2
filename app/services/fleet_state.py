"""Fleet state: what each truck is doing right now, and does it have room for another load?

Shared by the live map, the availability search and the admin console.
Pure functions - no database access, so they are cheap to call for every truck on every refresh.

Phases
  idle       parked, no cargo (status "Available")
  loading    at the pickup, being loaded
  unloading  at the drop, being unloaded
  outbound   moving to its destination ("In Transit")
  returning  heading back after delivering ("Returning")
"""
from __future__ import annotations

MIN_SPACE_PCT = 10  # a truck with less free space than this is treated as full

_PHASES = {"Available": "idle", "Loading": "loading", "Unloading": "unloading", "In Transit": "outbound", "Returning": "returning"}


def cargo_onboard(t) -> tuple:
    """(weight_kg, volume_m3) the truck is carrying - or has booked - for its CURRENT leg."""
    if t.status == "Returning":
        return max(t.loaded_weight_kg or 0.0, t.return_weight_kg or 0.0), max(t.loaded_volume_m3 or 0.0, t.return_volume_m3 or 0.0)
    if t.status in ("In Transit", "Loading"):
        return t.loaded_weight_kg or 0.0, t.loaded_volume_m3 or 0.0
    if t.status == "Unloading":
        # forward cargo is being dropped; only cargo booked for the return leg stays on board
        return t.return_weight_kg or 0.0, t.return_volume_m3 or 0.0
    return 0.0, 0.0


def movement_info(t) -> dict:
    cargo_w, cargo_v = cargo_onboard(t)
    max_w, max_v = t.max_weight_kg or 0.0, t.max_volume_m3 or 0.0
    free_w, free_v = max(0.0, max_w - cargo_w), max(0.0, max_v - cargo_v)
    pct = round(100 * min(free_w / max_w, free_v / max_v)) if max_w > 0 and max_v > 0 else 0
    phase = _PHASES.get(t.status, "idle")
    has_cargo = cargo_w > 0 or cargo_v > 0
    moving = phase in ("outbound", "returning")

    if phase == "idle":
        label = "Parked - free"
    elif phase == "loading":
        label = "Loading shipment"
    elif phase == "unloading":
        label = "Unloading shipment"
    elif phase == "outbound":
        label = "Moving with shipment" if has_cargo else "Moving empty"
    else:
        label = "Returning with shipment" if has_cargo else "Returning empty (empty run)"

    can_more = phase in ("idle", "outbound", "returning") and pct >= MIN_SPACE_PCT
    if not can_more:
        opportunity = None
    elif phase == "idle":
        opportunity = "Free truck - can take a new load now"
    elif phase == "outbound":
        opportunity = "Has space - can carry another load on its route" if has_cargo else "Empty - can carry a load on its route"
    else:
        opportunity = "Empty run - assign a return load" if not has_cargo else "Has space - can add another load on the way back"

    return {
        "phase": phase,
        "movementState": label,
        "isMoving": moving,
        "hasCargo": has_cargo,
        "emptyRun": moving and not has_cargo,
        "cargoOnboardKg": round(cargo_w, 1),
        "spaceLeftKg": round(free_w, 1),
        "spaceLeftM3": round(free_v, 2),
        "spaceLeftPct": pct,
        "canTakeMoreLoad": can_more,
        "opportunity": opportunity,
    }
