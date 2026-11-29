from __future__ import annotations

from typing import Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import LooseModel


class SafetyCheckRequest(BaseModel):
    """POST /safety/check. Provide ONE of: group_id, shipment_ids (one group of shipments to screen
    together). With neither, every consolidation group is screened (what the Bolt page uses)."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    group_id: Optional[str] = Field(None, validation_alias=AliasChoices("group_id", "groupId"))
    shipment_ids: Optional[list[str]] = Field(None, validation_alias=AliasChoices("shipment_ids", "shipmentIds"))

    @model_validator(mode="after")
    def _one(self):
        if self.group_id and self.shipment_ids:
            raise ValueError("Provide either group_id or shipment_ids, not both")
        if self.shipment_ids is not None and len(self.shipment_ids) == 0:
            raise ValueError("shipment_ids must not be empty")
        return self


class SafetyScreeningOut(LooseModel):
    """Superset of the frontend SafetyScreening type plus the spec's status/reasons/warnings/requiredActions."""

    groupId: str
    shipmentIds: list[str]
    cargoCategories: list[str] = Field(default_factory=list)
    result: str
    reason: str
    handlingConcerns: list[str] = Field(default_factory=list)
    requiredChecks: list[str] = Field(default_factory=list)
    suggestedAction: str = ""
    status: str
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    requiredActions: list[str] = Field(default_factory=list)
    passes: bool = False
    disclaimer: Optional[str] = None
