from __future__ import annotations

from typing import Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.core.constants import TruckStatus


class _Req(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")


class AdminAssignRequest(_Req):
    """POST /admin/assign. `kind` is optional: it is inferred from the truck's state (returning trucks take return loads)."""

    truck_id: str = Field(..., validation_alias=AliasChoices("truck_id", "truckId"))
    shipment_id: str = Field(..., validation_alias=AliasChoices("shipment_id", "shipmentId"))
    kind: Optional[Literal["forward", "return"]] = None


class AutoAssignRequest(_Req):
    dry_run: bool = Field(True, validation_alias=AliasChoices("dry_run", "dryRun"))
    limit: int = Field(25, ge=1, le=100)


class ReleaseRequest(_Req):
    reason: str = Field("", max_length=200)


class TruckLocationUpdate(_Req):
    """GPS ping from a tracker or driver app."""

    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)
    speed_kmh: Optional[float] = Field(None, ge=0, le=200, validation_alias=AliasChoices("speed_kmh", "speedKmh"))
    location_name: Optional[str] = Field(None, max_length=60, validation_alias=AliasChoices("location_name", "locationName"))


class TruckStatusUpdate(_Req):
    """Driver / dispatcher update: what the truck is doing and how much cargo is really on board."""

    status: TruckStatus
    loaded_weight_kg: Optional[float] = Field(None, ge=0, validation_alias=AliasChoices("loaded_weight_kg", "loadedWeightKg"))
    loaded_volume_m3: Optional[float] = Field(None, ge=0, validation_alias=AliasChoices("loaded_volume_m3", "loadedVolumeM3"))
    destination: Optional[str] = None
    return_destination: Optional[str] = Field(None, validation_alias=AliasChoices("return_destination", "returnDestination"))
    trip_status: Optional[str] = Field(None, max_length=160, validation_alias=AliasChoices("trip_status", "tripStatus"))
