from __future__ import annotations

from typing import Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import GeoPoint, LooseModel


class AssignmentCreate(BaseModel):
    """POST /assignments. Provide group_id (a consolidation group) OR shipment_ids (an ad-hoc group of
    currently Available shipments)."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    truck_id: str = Field(..., validation_alias=AliasChoices("truck_id", "truckId"))
    group_id: Optional[str] = Field(None, validation_alias=AliasChoices("group_id", "groupId"))
    shipment_ids: Optional[list[str]] = Field(None, validation_alias=AliasChoices("shipment_ids", "shipmentIds"))

    @model_validator(mode="after")
    def _one(self):
        if bool(self.group_id) == bool(self.shipment_ids):
            raise ValueError("Provide exactly one of group_id or shipment_ids")
        return self


class AssignmentResult(LooseModel):
    """Superset of the frontend AssignmentResult type."""

    success: bool
    assignmentId: str
    truckId: str
    groupId: str = ""
    message: str
    assignment: Optional[dict] = None


class AssignmentOut(LooseModel):
    id: str
    assignmentId: str
    kind: str
    truckId: str
    groupId: Optional[str] = None
    shipmentIds: list[str] = Field(default_factory=list)
    totalWeightKg: float = 0
    totalVolumeM3: float = 0
    screeningStatus: Optional[str] = None
    matchScore: float = 0
    estimatedCost: float = 0
    status: str = ""
    warnings: list[str] = Field(default_factory=list)
    createdAt: Optional[str] = None


class ReturnSearchRequest(BaseModel):
    """POST /return-loads/search (body optional): search one truck, or every truck with a return opportunity."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    truck_id: Optional[str] = Field(None, validation_alias=AliasChoices("truck_id", "truckId"))


class ReturnAssignRequest(BaseModel):
    """POST /return-loads/assign: book a suggested return load onto a truck."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    truck_id: str = Field(..., validation_alias=AliasChoices("truck_id", "truckId"))
    shipment_id: str = Field(..., validation_alias=AliasChoices("shipment_id", "shipmentId"))


class ReturnLoadOut(LooseModel):
    """Superset of the frontend ReturnLoad type."""

    id: str
    businessName: str
    cargoCategory: str
    weightKg: float
    volumeM3: float
    pickup: str
    pickupGeo: GeoPoint
    destination: str
    destinationGeo: GeoPoint
    additionalDistanceKm: float
    estimatedAdditionalCost: float
    safetyStatus: str
    matchingScore: float
    truckId: str = ""
    shipmentId: str = ""
    cargoName: str = ""
    compatibilityStatus: str = ""
    reasoning: list[str] = Field(default_factory=list)
