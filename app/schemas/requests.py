"""Schemas for the public portal (users ask) and the admin decision (admin accepts / offers an alternate / rejects)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.constants import TruckStatus
from app.schemas.shipment import ShipmentCreate
from app.schemas.truck import TruckCreate

OWNER_TOKEN_MIN, OWNER_TOKEN_MAX = 8, 80


class ShipmentRequestCreate(ShipmentCreate):
    """POST /public/requests/shipment. Everything ShipmentCreate accepts, plus who is asking and (optionally) which truck
    they would like. The customer only REQUESTS: nothing is assigned until an admin decides."""

    owner_token: str = Field(..., alias="ownerToken", min_length=OWNER_TOKEN_MIN, max_length=OWNER_TOKEN_MAX)
    contact: str = Field(..., min_length=5, max_length=120, description="Phone or email the admin can reach")
    requested_truck_id: Optional[str] = Field(None, alias="requestedTruckId", max_length=20)
    note: str = Field("", max_length=300)


class TruckRequestCreate(TruckCreate):
    """POST /public/requests/truck. A vehicle owner asks to register a vehicle; the truck only joins the fleet when approved."""

    owner_token: str = Field(..., alias="ownerToken", min_length=OWNER_TOKEN_MIN, max_length=OWNER_TOKEN_MAX)
    owner_name: str = Field(..., alias="ownerName", min_length=1, max_length=120)
    contact: str = Field(..., min_length=5, max_length=120)
    registration_number: str = Field(..., alias="registrationNumber", min_length=4, max_length=30)
    note: str = Field("", max_length=300)

    @field_validator("status")
    @classmethod
    def _allowed_status(cls, v: TruckStatus) -> TruckStatus:
        if v not in (TruckStatus.AVAILABLE, TruckStatus.IN_TRANSIT, TruckStatus.RETURNING):
            raise ValueError("status must be Available, In Transit or Returning")
        return v

    @model_validator(mode="after")
    def _trip(self):
        if self.status == TruckStatus.AVAILABLE:
            # a parked truck carries nothing and has no trip
            self.loaded_weight_kg, self.loaded_volume_m3 = 0.0, 0.0
            self.destination = None
        else:
            if not self.destination:
                raise ValueError("destination is required when the truck is on a trip")
            if self.destination == self.location_name:
                raise ValueError("destination must be different from the current city")
        return self


class DecisionRequest(BaseModel):
    """POST /admin/requests/{id}/decision.

    approve   shipment: give the load to the truck the customer asked for.  truck: register the vehicle.
    alternate shipment only: give the load to a different (more efficient) truck - `truckId` is required.
    reject    refuse the request; `note` is shown to the requester."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    action: Literal["approve", "alternate", "reject"]
    truck_id: Optional[str] = Field(None, validation_alias=AliasChoices("truck_id", "truckId"))
    note: str = Field("", max_length=300)
