from __future__ import annotations

from typing import Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.schemas.common import LooseModel


class SimulationGenerateRequest(BaseModel):
    """POST /simulation/generate (body optional).

    * replace=true  -> wipe the dataset and generate a full one (deterministic for a given seed).
    * dataset empty -> generate the full dataset.
    * dataset exists and replace=false -> NO duplication of the whole dataset; only `count` extra
      shipments are appended (count=0 is a no-op).
    """

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    seed: Optional[int] = None
    trucks: int = Field(20, ge=1, le=60)
    shipments: int = Field(60, ge=1, le=150, description="Forward shipment requests (spec: 50-100)")
    return_loads: int = Field(14, ge=0, le=60, validation_alias=AliasChoices("return_loads", "returnLoads"))
    count: Optional[int] = Field(None, ge=0, le=100, description="Extra shipments to append when a dataset already exists")
    replace: bool = False
    run_engines: bool = Field(True, validation_alias=AliasChoices("run_engines", "runEngines"),
                              description="Run consolidation + return-load search after generating so dashboards have data")
    start_time: Optional[str] = Field(None, validation_alias=AliasChoices("start_time", "startTime"),
                                      description="ISO datetime base for generated windows (default: now, floored to the hour)")


class SimulationTickRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    minutes: int = Field(30, ge=1, le=720, description="Simulated minutes to advance")
    new_shipments: int = Field(0, ge=0, le=20, validation_alias=AliasChoices("new_shipments", "newShipments"),
                               description="Also create this many new shipment requests")
    seed: Optional[int] = None


class SimulationResult(LooseModel):
    success: bool = True
    message: str = ""
