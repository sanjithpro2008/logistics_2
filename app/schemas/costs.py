from __future__ import annotations

from typing import Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.schemas.common import LooseModel


class CostEstimateRequest(BaseModel):
    """POST /costs/estimate: estimate individual vs shared cost for any set of shipments."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    shipment_ids: list[str] = Field(..., min_length=1, validation_alias=AliasChoices("shipment_ids", "shipmentIds"))
    truck_type: Optional[str] = Field(None, validation_alias=AliasChoices("truck_type", "truckType"))
    detour_km: float = Field(0.0, ge=0, validation_alias=AliasChoices("detour_km", "detourKm"))
    weight_factor: Optional[float] = Field(None, ge=0, le=1, validation_alias=AliasChoices("weight_factor", "weightFactor"),
                                           description="Share of the allocation driven by weight (rest by volume); defaults to config")


class CostAllocationOut(LooseModel):
    businessName: str
    shipmentIds: list[str]
    weightSharePct: float
    individualCost: float
    sharedCost: float
    savings: float


class CostBreakdownOut(LooseModel):
    """Superset of the frontend CostBreakdown type."""

    groupId: str
    destination: str
    individualCost: float
    sharedCost: float
    savings: float
    savingsPct: float
    allocations: list[CostAllocationOut]
    distanceKm: float
    costPerKm: float
    perShipment: list[dict] = Field(default_factory=list)
    vehicleType: str = ""
    sharedTrip: dict = Field(default_factory=dict)
    allocationModel: dict = Field(default_factory=dict)
    disclaimer: str = ""
