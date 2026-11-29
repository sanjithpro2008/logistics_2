"""SQLAlchemy ORM entities (Truck, Shipment, ConsolidationGroup, Assignment, ReturnMatch, ServiceRequest, EventLog, Meta).

All datetimes are naive UTC. List-like fields are stored as JSON.
"""
from __future__ import annotations

from sqlalchemy import JSON, Boolean, Column, DateTime, Float, Integer, String

from app.database.database import Base
from app.utils.helpers import utcnow


class Truck(Base):
    __tablename__ = "trucks"

    id = Column(String(20), primary_key=True)
    registration_number = Column(String(30), nullable=False)  # SIMULATED registration
    driver = Column(String(80), default="")
    company = Column(String(60), nullable=True)  # who made the vehicle, e.g. Tata (from the transporter's profile)
    model = Column(String(60), nullable=True)    # e.g. Ace Gold
    truck_type = Column(String(30), nullable=False)
    max_weight_kg = Column(Float, nullable=False)
    max_volume_m3 = Column(Float, nullable=False)
    loaded_weight_kg = Column(Float, nullable=False, default=0.0)
    loaded_volume_m3 = Column(Float, nullable=False, default=0.0)
    # load already committed for the RETURN leg (see return_matching_engine)
    return_weight_kg = Column(Float, nullable=False, default=0.0)
    return_volume_m3 = Column(Float, nullable=False, default=0.0)
    location_name = Column(String(60), default="")
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    origin_city = Column(String(40), nullable=True)
    destination = Column(String(40), nullable=True)
    return_destination = Column(String(40), nullable=True)
    home_city = Column(String(40), nullable=True)
    route_cities = Column(JSON, default=list)
    status = Column(String(20), nullable=False, default="Available")
    trip_status = Column(String(160), default="Idle")
    eta = Column(DateTime, nullable=True)
    speed_kmh = Column(Float, default=45.0)


class Shipment(Base):
    __tablename__ = "shipments"

    id = Column(String(20), primary_key=True)
    business_name = Column(String(120), nullable=False)
    cargo_name = Column(String(160), nullable=False)
    category = Column(String(40), nullable=False)
    subcategory = Column(String(80), nullable=True)
    weight_kg = Column(Float, nullable=False)
    volume_m3 = Column(Float, nullable=False)
    origin = Column(String(40), nullable=False)
    destination = Column(String(40), nullable=False)
    pickup_start = Column(DateTime, nullable=False)
    pickup_end = Column(DateTime, nullable=False)
    delivery_deadline = Column(DateTime, nullable=False)
    handling = Column(JSON, default=list)
    temperature_req = Column(String(60), nullable=True)
    hazardous = Column(Boolean, default=False, nullable=False)
    un_number = Column(String(20), nullable=True)
    hazard_class = Column(String(20), nullable=True)
    packaging = Column(String(200), nullable=True)
    status = Column(String(20), nullable=False, default="Available")
    compatibility_status = Column(String(30), nullable=False, default="REVIEW_REQUIRED")
    compatibility_notes = Column(JSON, default=list)
    return_load = Column(Boolean, default=False, nullable=False)
    group_id = Column(String(20), nullable=True)
    truck_id = Column(String(20), nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)


class ConsolidationGroup(Base):
    __tablename__ = "consolidation_groups"

    id = Column(String(20), primary_key=True)
    shipment_ids = Column(JSON, default=list)
    origin = Column(String(40))
    destination = Column(String(40))
    stops = Column(JSON, default=list)
    total_weight_kg = Column(Float, default=0.0)
    total_volume_m3 = Column(Float, default=0.0)
    distance_km = Column(Float, default=0.0)
    screening_status = Column(String(30), default="REVIEW_REQUIRED")
    screening = Column(JSON, default=dict)
    shared_cost = Column(Float, default=0.0)
    individual_cost = Column(Float, default=0.0)
    savings = Column(Float, default=0.0)
    savings_pct = Column(Float, default=0.0)
    vehicle_type = Column(String(30))
    suggested_truck_id = Column(String(20), nullable=True)
    status = Column(String(20), default="Recommended")  # Recommended | Held | Blocked | Assigned
    reasoning = Column(JSON, default=list)
    cost_detail = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utcnow, nullable=False)


class Assignment(Base):
    __tablename__ = "assignments"

    id = Column(String(20), primary_key=True)
    kind = Column(String(10), default="forward")  # forward | return
    truck_id = Column(String(20), nullable=False)
    group_id = Column(String(20), nullable=True)
    shipment_ids = Column(JSON, default=list)
    total_weight_kg = Column(Float, default=0.0)
    total_volume_m3 = Column(Float, default=0.0)
    screening_status = Column(String(30))
    match_score = Column(Float, default=0.0)
    estimated_cost = Column(Float, default=0.0)
    status = Column(String(20), default="Confirmed")  # Confirmed | In Transit | Completed
    safety_review = Column(JSON, nullable=True)
    warnings = Column(JSON, default=list)
    created_at = Column(DateTime, default=utcnow, nullable=False)


class ReturnMatch(Base):
    __tablename__ = "return_matches"

    id = Column(String(20), primary_key=True)
    truck_id = Column(String(20), nullable=False)
    shipment_id = Column(String(20), nullable=False)
    score = Column(Float, default=0.0)
    additional_km = Column(Float, default=0.0)
    additional_cost = Column(Float, default=0.0)
    safety_status = Column(String(30))
    status = Column(String(20), default="Suggested")  # Suggested | Assigned
    payload = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utcnow, nullable=False)


class ServiceRequest(Base):
    """A request raised from the public portal and decided by an admin.

    kind 'shipment': a customer asks for a truck for a load (a Shipment row with status 'Requested' is created so it
    can be screened, but it stays out of every queue until an admin approves it).
    kind 'truck':    a vehicle owner asks to register a vehicle (the Truck row is only created on approval).
    Without user accounts, `owner_token` is a random id the browser keeps in localStorage to find 'my' requests.
    """

    __tablename__ = "service_requests"

    id = Column(String(20), primary_key=True)
    kind = Column(String(12), nullable=False)                         # shipment | truck
    status = Column(String(20), nullable=False, default="Pending")    # Pending | Approved | Rejected | Cancelled
    decision = Column(String(12), nullable=True)                      # accepted | alternate | assigned | approved | rejected
    owner_token = Column(String(80), nullable=False, index=True)
    requester_name = Column(String(120), nullable=False)
    contact = Column(String(120), nullable=False)
    note = Column(String(300), default="")                            # the requester's note
    summary = Column(String(200), default="")
    payload = Column(JSON, default=dict)
    shipment_id = Column(String(20), nullable=True)
    requested_truck_id = Column(String(20), nullable=True)
    truck_id = Column(String(20), nullable=True)                      # truck assigned (shipment) or created (registration)
    assignment_id = Column(String(20), nullable=True)
    admin_note = Column(String(300), default="")
    created_at = Column(DateTime, default=utcnow, nullable=False)
    decided_at = Column(DateTime, nullable=True)


class EventLog(Base):
    __tablename__ = "event_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(40))
    type = Column(String(40), index=True)
    ts = Column(DateTime, default=utcnow)
    source = Column(String(40))
    payload = Column(JSON, default=dict)


class Meta(Base):
    __tablename__ = "meta"

    key = Column(String(60), primary_key=True)
    value = Column(JSON, default=dict)
