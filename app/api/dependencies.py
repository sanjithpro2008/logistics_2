"""Shared FastAPI dependencies and small lookup helpers."""
from __future__ import annotations

from typing import Annotated, Optional

from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.errors import not_found, unprocessable
from app.database.database import get_db
from app.models.entities import ConsolidationGroup, Shipment, Truck

DbSession = Annotated[Session, Depends(get_db)]


def get_group_or_404(db: Session, group_id: str) -> ConsolidationGroup:
    g = db.get(ConsolidationGroup, group_id)
    if not g:
        raise not_found("Consolidation group", group_id)
    return g


def get_truck_or_404(db: Session, truck_id: str) -> Truck:
    t = db.get(Truck, truck_id)
    if not t:
        raise not_found("Truck", truck_id)
    return t


def get_shipments_or_404(db: Session, ids: list) -> list:
    out = []
    for i in dict.fromkeys(ids):
        s = db.get(Shipment, i)
        if not s:
            raise not_found("Shipment", i)
        out.append(s)
    return out


def parse_ids(values: Optional[list]) -> list:
    """Accept repeated query params and/or comma separated values: ?shipment_ids=A,B&shipment_ids=C."""
    out: list = []
    for v in values or []:
        out += [p.strip() for p in str(v).split(",") if p.strip()]
    return list(dict.fromkeys(out))


def require_ids(ids: list, what: str = "shipment_ids") -> list:
    if not ids:
        raise unprocessable("MISSING_PARAMETER", f"Provide {what} (or a group_id).")
    return ids
