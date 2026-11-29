"""Event generation, serialization and publishing.

Flow:  publish() -> serialize -> adapter (local buffer, or mirrored to Condense/Kafka)
                 -> event_consumer.consume() applies the event to stored state and logs it.
"""
from __future__ import annotations

import json
import uuid

from app.streaming.condense_adapter import get_adapter
from app.utils.helpers import iso_z, utcnow

TRUCK_LOCATION_UPDATED = "TRUCK_LOCATION_UPDATED"
SHIPMENT_CREATED = "SHIPMENT_CREATED"
SHIPMENT_UPDATED = "SHIPMENT_UPDATED"
TRUCK_STATUS_CHANGED = "TRUCK_STATUS_CHANGED"
CONSOLIDATION_CREATED = "CONSOLIDATION_CREATED"
TRUCK_ASSIGNED = "TRUCK_ASSIGNED"
RETURN_LOAD_MATCHED = "RETURN_LOAD_MATCHED"
SAFETY_SCREENING_COMPLETED = "SAFETY_SCREENING_COMPLETED"

EVENT_TYPES = (
    TRUCK_LOCATION_UPDATED, SHIPMENT_CREATED, SHIPMENT_UPDATED, TRUCK_STATUS_CHANGED,
    CONSOLIDATION_CREATED, TRUCK_ASSIGNED, RETURN_LOAD_MATCHED, SAFETY_SCREENING_COMPLETED,
)

INSTANCE_ID = uuid.uuid4().hex[:12]


def make_event(event_type: str, payload: dict) -> dict:
    return {
        "eventId": uuid.uuid4().hex,
        "type": event_type,
        "timestamp": iso_z(utcnow()),
        "source": "loadloop-backend",
        "instanceId": INSTANCE_ID,
        "payload": payload,
    }


def serialize(event: dict) -> bytes:
    return json.dumps(event, default=str).encode("utf-8")


def publish(db, event_type: str, payload: dict) -> dict:
    """Publish an event and apply it to stored state (caller commits the session)."""
    if event_type not in EVENT_TYPES:
        raise ValueError(f"Unknown event type '{event_type}'")
    event = make_event(event_type, payload)
    key = str(payload.get("truckId") or payload.get("shipmentId") or payload.get("groupId") or event["eventId"])
    try:
        get_adapter().publish(key, serialize(event))
    except Exception:  # streaming problems must never break business flows
        pass
    from app.streaming.event_consumer import consume

    consume(db, event)
    return event
