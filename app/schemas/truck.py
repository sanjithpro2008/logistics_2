from __future__ import annotations

from typing import Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.constants import VEHICLE_TYPES, TruckStatus
from app.schemas.common import GeoPoint, LooseModel
from app.utils.distance import canonical_city


def _city(value: Optional[str], field: str) -> Optional[str]:
    if value is None or str(value).strip() == "":
        return None
    c = canonical_city(str(value).split(",")[0])
    if c is None:
        raise ValueError(f"{field}: '{value}' is not one of the simulated cities")
    return c


class TruckCreate(BaseModel):
    """POST /trucks. Capacity defaults come from the illustrative vehicle table when omitted."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    registration_number: Optional[str] = Field(None, alias="registrationNumber", description="Simulated registration number; auto-generated if omitted")
    driver: str = ""
    company: Optional[str] = Field(None, max_length=60, description="Who made the vehicle, e.g. Tata")
    model: Optional[str] = Field(None, max_length=60, description="Vehicle model, e.g. Ace Gold")
    truck_type: str = Field(..., alias="truckType")
    max_weight_kg: Optional[float] = Field(None, alias="maxWeightKg", gt=0)
    max_volume_m3: Optional[float] = Field(None, alias="maxVolumeM3", gt=0)
    loaded_weight_kg: float = Field(0.0, alias="loadedWeightKg", ge=0)
    loaded_volume_m3: float = Field(0.0, alias="loadedVolumeM3", ge=0)
    location_name: str = Field(..., alias="locationName", description="Simulated city the truck is currently at")
    destination: Optional[str] = None
    return_destination: Optional[str] = Field(None, alias="returnDestination")
    route_cities: list[str] = Field(default_factory=list, alias="routeCities")
    status: TruckStatus = TruckStatus.AVAILABLE
    trip_status: Optional[str] = Field(None, alias="tripStatus")

    @field_validator("company", "model")
    @classmethod
    def _label(cls, v: Optional[str]) -> Optional[str]:
        v = (v or "").strip()
        return v or None

    @field_validator("truck_type")
    @classmethod
    def _type(cls, v: str) -> str:
        for name in VEHICLE_TYPES:
            if name.lower() == v.strip().lower():
                return name
        raise ValueError(f"truckType must be one of {list(VEHICLE_TYPES)}")

    @field_validator("location_name")
    @classmethod
    def _loc(cls, v: str) -> str:
        return _city(v, "locationName")  # type: ignore[return-value]

    @field_validator("destination", "return_destination")
    @classmethod
    def _dest(cls, v: Optional[str]) -> Optional[str]:
        return _city(v, "city")

    @field_validator("route_cities")
    @classmethod
    def _route(cls, v: list[str]) -> list[str]:
        return [_city(c, "routeCities") for c in v]  # type: ignore[misc]

    @model_validator(mode="after")
    def _capacity(self):
        spec = VEHICLE_TYPES[self.truck_type]
        if self.max_weight_kg is None:
            self.max_weight_kg = spec["max_weight_kg"]
        if self.max_volume_m3 is None:
            self.max_volume_m3 = spec["max_volume_m3"]
        if self.loaded_weight_kg > self.max_weight_kg + 1e-9:
            raise ValueError("loadedWeightKg exceeds maxWeightKg (load capacity can never be exceeded)")
        if self.loaded_volume_m3 > self.max_volume_m3 + 1e-9:
            raise ValueError("loadedVolumeM3 exceeds maxVolumeM3 (load capacity can never be exceeded)")
        return self


class TruckOut(LooseModel):
    id: str
    driver: str = ""
    company: str = ""
    model: str = ""
    location: GeoPoint
    locationName: str = ""
    destination: str = ""
    destinationGeo: GeoPoint
    totalCapacityKg: float
    loadedWeightKg: float
    remainingCapacityKg: float
    status: str
    route: str = ""
    speedKmh: float = 0
    etaHours: float = 0
    registrationNumber: str = ""
    truckType: str = ""
    totalVolumeM3: float = 0
    loadedVolumeM3: float = 0
    remainingVolumeM3: float = 0
    returnDestination: Optional[str] = None
    tripStatus: str = ""
    estimatedArrival: Optional[str] = None
