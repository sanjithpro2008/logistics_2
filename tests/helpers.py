"""Test factories (plain functions, imported by the test modules)."""
from __future__ import annotations

from datetime import timedelta

from app.core.constants import CITIES, VEHICLE_TYPES
from app.models.entities import Truck
from app.services.shipment_service import create_shipment
from app.utils.helpers import next_id, utcnow

# Pickup windows are in the future relative to the real clock so time checks never depend on "today".
BASE = (utcnow() + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
NOW = BASE - timedelta(hours=2)


def make_ship(db, **over):
    """Create + screen + commit a shipment. Defaults: ordinary 400 kg / 2.5 m3 cargo Coimbatore -> Chennai."""
    fields = dict(
        business_name="Biz A", cargo_name="Cotton yarn bales", category="General", subcategory="Textiles",
        weight_kg=400.0, volume_m3=2.5, origin="Coimbatore", destination="Chennai",
        pickup_start=BASE, pickup_end=BASE + timedelta(hours=6), delivery_deadline=BASE + timedelta(hours=48),
        handling=["keep dry"], temperature_req=None, hazardous=False, un_number=None, hazard_class=None,
        packaging="Woven bales, shrink-wrapped", return_load=False,
    )
    fields.update(over)
    s = create_shipment(db, fields)
    db.commit()
    return s


def food(db, **over):
    base = dict(business_name="Annapoorna Foods", cargo_name="Packed rice bags", category="Food", subcategory="Staples",
                handling=["keep dry"], packaging="25 kg PP bags on pallets")
    base.update(over)
    return make_ship(db, **base)


def solvent(db, **over):
    """Verified flammable liquid (class 3, UN1263, UN-rated packaging)."""
    base = dict(business_name="Velan Engineering Works", cargo_name="Paint thinner (flammable liquid)", category="Hazardous",
                subcategory="Flammable liquid", hazardous=True, un_number="UN1263", hazard_class="3",
                handling=["keep upright", "secure tightly"], packaging="UN-rated 20L steel drums on pallets")
    base.update(over)
    return make_ship(db, **base)


def oxidiser(db, **over):
    base = dict(business_name="Bharat Lighting Co", cargo_name="Pool disinfectant granules", category="Hazardous",
                subcategory="Oxidiser", hazardous=True, un_number="UN1748", hazard_class="5.1",
                handling=["keep dry"], packaging="UN-rated HDPE drums")
    base.update(over)
    return make_ship(db, **base)


def make_truck(db, **over):
    ids = [r[0] for r in db.query(Truck.id).all()]
    ttype = over.get("truck_type", "LCV")
    spec = VEHICLE_TYPES[ttype]
    city = over.get("location_name", "Coimbatore")
    lat, lng = CITIES.get(city, CITIES["Coimbatore"])
    fields = dict(
        id=next_id("TRK-", ids), registration_number="TN 38 TEST 0001", driver="Test Driver", truck_type=ttype,
        max_weight_kg=spec["max_weight_kg"], max_volume_m3=spec["max_volume_m3"], loaded_weight_kg=0.0, loaded_volume_m3=0.0,
        return_weight_kg=0.0, return_volume_m3=0.0, location_name=city, lat=lat, lng=lng, origin_city=city,
        destination=None, return_destination=None, home_city=city, route_cities=[city], status="Available",
        trip_status="Idle", eta=None, speed_kmh=45.0,
    )
    fields.update(over)
    t = Truck(**fields)
    db.add(t)
    db.commit()
    return t


def returning_truck(db, **over):
    """A truck heading Chennai -> Coimbatore (its return leg), currently at Chennai."""
    base = dict(location_name="Chennai", lat=CITIES["Chennai"][0], lng=CITIES["Chennai"][1], origin_city="Chennai",
                destination="Coimbatore", return_destination="Coimbatore", home_city="Coimbatore",
                route_cities=["Chennai", "Coimbatore"], status="Returning", trip_status="Returning empty to Coimbatore")
    base.update(over)
    return make_truck(db, **base)


def return_ship(db, **over):
    base = dict(origin="Chennai", destination="Coimbatore", return_load=True, business_name="Coastal Spice Traders")
    base.update(over)
    return make_ship(db, **base)


def api_ship(**over) -> dict:
    """JSON body for POST /shipments (frontend-style camelCase keys)."""
    body = {
        "businessName": "Kongu Textiles Pvt Ltd", "cargoName": "Cotton yarn bales", "category": "General", "weightKg": 400,
        "volumeM3": 2.5, "origin": "Coimbatore", "destination": "Chennai", "pickupWindowStart": BASE.isoformat(),
        "pickupWindowEnd": (BASE + timedelta(hours=6)).isoformat(), "deliveryDeadline": (BASE + timedelta(hours=48)).isoformat(),
        "handlingRequirements": ["keep dry"], "packaging": "Woven bales, shrink-wrapped",
    }
    body.update(over)
    return body
