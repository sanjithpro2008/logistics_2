"""Event consumption: applies events to stored state and records them in the event log.

consume() is used in-process for every published event (local simulated stream). An OPTIONAL
background consumer (run_condense_consumer) can additionally read events produced by OTHER
producers from the Condense/Kafka topic - disabled by default and unverified against a live
Condense workspace.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from typing import Optional

from app.core.config import get_settings
from app.models.entities import EventLog, Shipment, Truck


def _dt(value) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).rstrip("Z"))
    except ValueError:
        return None


def _truck_location(db, p: dict) -> None:
    t = db.get(Truck, p.get("truckId"))
    if not t:
        return
    t.lat, t.lng = p["lat"], p["lng"]
    if p.get("locationName"):
        t.location_name = p["locationName"]
    if "eta" in p:
        t.eta = _dt(p["eta"])


_TRUCK_FIELDS = {
    "status": "status", "tripStatus": "trip_status", "originCity": "origin_city", "destination": "destination",
    "returnDestination": "return_destination", "homeCity": "home_city", "routeCities": "route_cities",
    "loadedWeightKg": "loaded_weight_kg", "loadedVolumeM3": "loaded_volume_m3",
    "returnWeightKg": "return_weight_kg", "returnVolumeM3": "return_volume_m3",
    "locationName": "location_name", "lat": "lat", "lng": "lng",
}


def _truck_status(db, p: dict) -> None:
    t = db.get(Truck, p.get("truckId"))
    if not t:
        return
    for key, attr in _TRUCK_FIELDS.items():
        if key in p:
            setattr(t, attr, p[key])
    if "eta" in p:
        t.eta = _dt(p["eta"])


def _shipment_updated(db, p: dict) -> None:
    s = db.get(Shipment, p.get("shipmentId"))
    if not s:
        return
    if "status" in p:
        s.status = p["status"]
    if "truckId" in p:
        s.truck_id = p["truckId"]
    if "groupId" in p:
        s.group_id = p["groupId"]


HANDLERS = {
    "TRUCK_LOCATION_UPDATED": _truck_location,
    "TRUCK_STATUS_CHANGED": _truck_status,
    "SHIPMENT_UPDATED": _shipment_updated,
    # SHIPMENT_CREATED / CONSOLIDATION_CREATED / TRUCK_ASSIGNED / RETURN_LOAD_MATCHED /
    # SAFETY_SCREENING_COMPLETED: state is already written by the originating service; the
    # consumer only logs them (so the event log is the single audit trail).
}


def consume(db, event: dict) -> None:
    handler = HANDLERS.get(event["type"])
    if handler:
        handler(db, event.get("payload", {}))
    db.add(
        EventLog(
            event_id=event.get("eventId"),
            type=event["type"],
            ts=_dt(event.get("timestamp")),
            source=event.get("source"),
            payload=event.get("payload", {}),
        )
    )
    db.flush()


def run_condense_consumer(stop: threading.Event) -> None:  # pragma: no cover - needs a live broker
    """Read events from the Condense topic that were produced by OTHER instances. UNVERIFIED."""
    from app.database.database import SessionLocal
    from app.streaming.event_producer import INSTANCE_ID

    s = get_settings()
    try:
        from confluent_kafka import Consumer
    except ImportError:
        return
    conf = {
        "bootstrap.servers": s.condense_bootstrap_servers,
        "security.protocol": s.condense_security_protocol,
        "group.id": s.condense_consumer_group,
        "auto.offset.reset": "latest",
    }
    if s.condense_security_protocol.upper().startswith("SASL"):
        conf.update({"sasl.mechanism": s.condense_sasl_mechanism, "sasl.username": s.condense_sasl_username, "sasl.password": s.condense_sasl_password})
    if s.condense_ssl_ca_location:
        conf["ssl.ca.location"] = s.condense_ssl_ca_location
    consumer = Consumer(conf)
    consumer.subscribe([s.condense_topic])
    try:
        while not stop.is_set():
            msg = consumer.poll(1.0)
            if msg is None or msg.error():
                continue
            try:
                event = json.loads(msg.value())
            except Exception:
                continue
            if event.get("instanceId") == INSTANCE_ID:
                continue  # our own event, already applied in-process
            db = SessionLocal()
            try:
                consume(db, event)
                db.commit()
            except Exception:
                db.rollback()
            finally:
                db.close()
    finally:
        consumer.close()
