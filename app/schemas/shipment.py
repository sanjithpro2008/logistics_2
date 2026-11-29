from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.cargo_rules import CANONICAL_CATEGORY
from app.schemas.common import GeoPoint, LooseModel
from app.utils.distance import canonical_city
from app.utils.helpers import split_list, to_naive_utc

MAX_WEIGHT_KG = 30000.0
MAX_VOLUME_M3 = 100.0
DEFAULT_PICKUP_WINDOW_HOURS = 6

# Alternate key names accepted on input (frontend form keys and spec names) -> canonical field names
_ALIASES = {
    "pickupLocation": "origin",
    "pickupAt": "pickupWindowStart",
    "temperatureRequirements": "temperatureReq",
    "handling": "handlingRequirements",
}


class ShipmentCreate(BaseModel):
    """POST /shipments. Accepts both the Bolt form keys (pickupLocation, pickupAt, handling...) and the
    spec names (origin, pickupWindowStart, handlingRequirements...). Unknown cargo categories are
    accepted but will be screened as REVIEW_REQUIRED (never auto-approved)."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    business_name: str = Field(..., alias="businessName", min_length=1, max_length=120)
    cargo_name: str = Field(..., alias="cargoName", min_length=1, max_length=160)
    category: str = Field(..., min_length=1, max_length=40)
    subcategory: Optional[str] = Field(None, max_length=80)
    weight_kg: float = Field(..., alias="weightKg", gt=0, le=MAX_WEIGHT_KG)
    volume_m3: float = Field(..., alias="volumeM3", gt=0, le=MAX_VOLUME_M3)
    origin: str
    destination: str
    pickup_start: datetime = Field(..., alias="pickupWindowStart")
    pickup_end: Optional[datetime] = Field(None, alias="pickupWindowEnd")
    delivery_deadline: datetime = Field(..., alias="deliveryDeadline")
    handling: list[str] = Field(default_factory=list, alias="handlingRequirements")
    temperature_req: Optional[str] = Field(None, alias="temperatureReq")
    hazardous: bool = False
    un_number: Optional[str] = Field(None, alias="unNumber")
    hazard_class: Optional[str] = Field(None, alias="hazardClass")
    packaging: Optional[str] = None
    return_load: bool = Field(False, alias="returnLoad")

    @model_validator(mode="before")
    @classmethod
    def _rename(cls, data: Any):
        if not isinstance(data, dict):
            return data
        out = dict(data)
        for old, new in _ALIASES.items():
            if old in out and new not in out:
                out[new] = out.pop(old)
        if "pickup_location" in out and "origin" not in out:
            out["origin"] = out.pop("pickup_location")
        return out

    @field_validator("handling", mode="before")
    @classmethod
    def _handling(cls, v: Any) -> list[str]:
        return split_list(v)

    @field_validator("origin", "destination")
    @classmethod
    def _city(cls, v: str) -> str:
        c = canonical_city(v.split(",")[0])
        if c is None:
            raise ValueError(f"'{v}' is not one of the simulated cities (Coimbatore, Tiruppur, Salem, Chennai, Bengaluru, Kochi, Madurai, Trichy)")
        return c

    @field_validator("category")
    @classmethod
    def _cat(cls, v: str) -> str:
        return CANONICAL_CATEGORY.get(v.strip().lower(), v.strip())

    @field_validator("temperature_req", "un_number", "hazard_class", "packaging", "subcategory")
    @classmethod
    def _blank_to_none(cls, v: Optional[str]) -> Optional[str]:
        return v.strip() or None if isinstance(v, str) else v

    @model_validator(mode="after")
    def _consistency(self):
        self.pickup_start = to_naive_utc(self.pickup_start)
        self.pickup_end = to_naive_utc(self.pickup_end) if self.pickup_end else self.pickup_start + timedelta(hours=DEFAULT_PICKUP_WINDOW_HOURS)
        self.delivery_deadline = to_naive_utc(self.delivery_deadline)
        if self.origin == self.destination:
            raise ValueError("origin and destination must differ")
        if self.pickup_end < self.pickup_start:
            raise ValueError("pickupWindowEnd must not be before the pickup window start")
        if self.delivery_deadline <= self.pickup_start:
            raise ValueError("deliveryDeadline must be after the pickup time")
        return self

    def to_fields(self) -> dict:
        """Column values for the Shipment ORM entity (id/status are assigned by the service)."""
        return {
            "business_name": self.business_name, "cargo_name": self.cargo_name, "category": self.category,
            "subcategory": self.subcategory, "weight_kg": self.weight_kg, "volume_m3": self.volume_m3,
            "origin": self.origin, "destination": self.destination, "pickup_start": self.pickup_start,
            "pickup_end": self.pickup_end, "delivery_deadline": self.delivery_deadline, "handling": self.handling,
            "temperature_req": self.temperature_req, "hazardous": self.hazardous, "un_number": self.un_number,
            "hazard_class": self.hazard_class, "packaging": self.packaging, "return_load": self.return_load,
        }


class ShipmentOut(LooseModel):
    id: str
    businessName: str
    cargoName: str
    category: str
    weightKg: float
    volumeM3: float
    pickupLocation: str
    pickupGeo: GeoPoint
    destination: str
    destinationGeo: GeoPoint
    pickupAt: str
    deliveryDeadline: str
    handling: str = ""
    temperatureRequirements: Optional[str] = None
    hazardous: bool = False
    unNumber: Optional[str] = None
    hazardClass: Optional[str] = None
    packaging: Optional[str] = None
    status: str
    shipmentStatus: str
    compatibilityStatus: str
    compatibilityLabel: str = ""
    compatibilityNotes: list[str] = Field(default_factory=list)
