from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from app.api.dependencies import DbSession
from app.services import availability_service

router = APIRouter(tags=["Availability search"])


@router.get("/availability/search", summary="Simple search: which trucks are free, coming back empty, or have space on the way?")
def search(db: DbSession,
           from_city: str = Query(..., alias="from", description="Pickup city"),
           to_city: Optional[str] = Query(None, alias="to", description="Drop city (optional)"),
           weight_kg: Optional[float] = Query(None, alias="weightKg", gt=0, description="Cargo weight; trucks with less room are hidden"),
           volume_m3: Optional[float] = Query(None, alias="volumeM3", gt=0, description="Cargo volume; trucks with less room are hidden"),
           kind: Optional[list[str]] = Query(None, description="free | empty_return | return_space | on_the_way (repeat to combine)"),
           limit: int = Query(20, ge=1, le=50)):
    return availability_service.search(db, from_city, to_city, weight_kg, volume_m3, kind, limit)
