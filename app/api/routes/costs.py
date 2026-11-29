from __future__ import annotations

from fastapi import APIRouter

from app.api.dependencies import DbSession, get_group_or_404, get_shipments_or_404
from app.core.constants import VEHICLE_TYPES
from app.core.errors import unprocessable
from app.schemas.costs import CostBreakdownOut, CostEstimateRequest
from app.services.cost_engine import DISCLAIMER, group_cost, needs_reefer
from app.services.safety_engine import screen
from app.services.serializers import cost_out
from app.utils.distance import DISTANCE_NOTE
from app.utils.routing import plan_route, route_label

router = APIRouter(prefix="/costs", tags=["Costs"])


# NOTE: "/estimate" (POST) and "/{group_id}" (GET) use different methods, so there is no path clash.
@router.post("/estimate", summary="Estimate individual vs shared cost for any set of shipments")
def estimate(body: CostEstimateRequest, db: DbSession):
    """Illustrative cost model (base + per-km + optional detour + handling). Allocation = weight_factor x weight share +
    (1 - weight_factor) x volume share; allocations always sum exactly to the shared trip cost. NOT a market quotation."""
    ships = get_shipments_or_404(db, body.shipment_ids)
    vehicle = None
    if body.truck_type:
        vehicle = next((n for n in VEHICLE_TYPES if n.lower() == body.truck_type.strip().lower()), None)
        if vehicle is None:
            raise unprocessable("INVALID_TRUCK_TYPE", f"truck_type must be one of {list(VEHICLE_TYPES)}")
    plan = plan_route(ships)
    costs = group_cost(ships, plan["total_km"], vehicle, body.detour_km, body.weight_factor)
    spec = VEHICLE_TYPES[costs["vehicleType"]]
    tw, tv = sum(s.weight_kg for s in ships), sum(s.volume_m3 for s in ships)
    warnings = []
    if tw > spec["max_weight_kg"] or tv > spec["max_volume_m3"]:
        warnings.append(f"Combined {tw:.0f} kg / {tv:.1f} m3 exceeds a {costs['vehicleType']} - estimate is only indicative.")
    if needs_reefer(ships) and not spec["reefer"]:
        warnings.append("Temperature-controlled cargo requires a reefer truck.")
    sc = screen(ships)
    if not sc.passes:
        warnings.append(f"Safety screening is {sc.status.value}: this combination cannot be consolidated until resolved.")
    return {"groupId": "ESTIMATE", "destination": plan["last"], "individualCost": costs["individualTotal"], "sharedCost": costs["sharedTotal"],
            "savings": costs["savings"], "savingsPct": costs["savingsPct"], "allocations": costs["allocations"], "distanceKm": plan["total_km"],
            "costPerKm": costs["costPerKm"], "perShipment": costs["perShipment"], "vehicleType": costs["vehicleType"], "sharedTrip": costs["sharedTrip"],
            "allocationModel": costs["allocationModel"], "route": route_label(plan), "distanceNote": DISTANCE_NOTE,
            "screeningStatus": sc.status.value, "warnings": warnings, "disclaimer": DISCLAIMER}


@router.get("/{group_id}", response_model=CostBreakdownOut, summary="Cost breakdown and allocation for a consolidation group")
def group_costs(group_id: str, db: DbSession):
    return cost_out(get_group_or_404(db, group_id))
