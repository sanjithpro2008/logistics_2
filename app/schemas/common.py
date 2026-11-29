"""Shared schema helpers. Response models allow extra fields so the API can stay a superset of what
the Bolt frontend's TypeScript types expect (camelCase keys)."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class LooseModel(BaseModel):
    """Declares the core documented fields; any additional keys the service returns are passed through."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)


class GeoPoint(BaseModel):
    lat: float
    lng: float


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: object | None = None


class ErrorResponse(BaseModel):
    success: bool = False
    message: str
    error: ErrorDetail
