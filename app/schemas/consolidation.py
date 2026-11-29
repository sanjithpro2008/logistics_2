from __future__ import annotations

from typing import Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.schemas.common import GeoPoint, LooseModel


class ConsolidationRunRequest(BaseModel):
    """POST /consolidation/run (body optional)."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    max_group_size: Optional[int] = Field(None, ge=2, le=10, validation_alias=AliasChoices("max_group_size", "maxGroupSize"))
    shipment_ids: Optional[list[str]] = Field(None, validation_alias=AliasChoices("shipment_ids", "shipmentIds"))
    include_held: bool = Field(True, validation_alias=AliasChoices("include_held", "includeHeld"))


class ConsolidationGroupOut(LooseModel):
    """Superset of the frontend ConsolidationGroup type."""

    id: str
    destination: str
    destinationGeo: GeoPoint
    shipmentIds: list[str]
    shipmentCount: int
    totalWeightKg: float
    totalVolumeM3: float
    route: str
    estimatedCost: float
    individualCost: float
    potentialSavings: float
    safetyStatus: str
    suggestedTruckId: Optional[str] = None
    origin: str = ""
    distanceKm: float = 0
    distanceNote: str = ""
    savingsPct: float = 0
    vehicleType: str = ""
    status: str = ""
    screeningStatus: str = ""
    screeningReasons: list[str] = Field(default_factory=list)
    reasoning: list[str] = Field(default_factory=list)


class TruckMatchOut(LooseModel):
    """Superset of the frontend TruckMatch type."""

    truckId: str
    driver: str = ""
    totalCapacityKg: float
    loadedWeightKg: float
    availableCapacityKg: float
    routeCompatible: bool
    detourKm: float
    deliveryFeasible: bool
    estimatedCost: float
    matchingScore: float
    matchReasoning: list[str] = Field(default_factory=list)
    availableVolumeM3: float = 0
    estimatedArrival: Optional[str] = None
    routeSuitability: str = ""
