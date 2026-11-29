"""Deterministic data simulation + a small tick-based state machine.

EVERYTHING here is SIMULATED: truck positions are interpolated between city-level coordinates (no real
GPS), registrations/drivers/businesses are invented, and distances are estimates. With the same seed
(and start_time) the generated dataset is identical.

tick() does not write truck/shipment state directly: it emits events (TRUCK_LOCATION_UPDATED,
TRUCK_STATUS_CHANGED, SHIPMENT_UPDATED...) through the streaming layer and the event consumer applies
them to stored state - so the same path works with the local simulated stream or a Condense topic.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Optional

from app.core.config import get_settings
from app.core.constants import CITIES, VEHICLE_TYPES
from app.models.entities import Assignment, ConsolidationGroup, EventLog, Meta, ReturnMatch, Shipment, Truck
from app.services.shipment_service import create_shipment
from app.streaming import event_producer as ev
from app.utils.distance import haversine_km, interpolate, move_towards, nearest_city
from app.utils.helpers import iso_z, utcnow
from app.utils.routing import city_km, coords, travel_hours

HOME_WEIGHTS = {"Coimbatore": 8, "Tiruppur": 2, "Chennai": 3, "Bengaluru": 2, "Madurai": 2, "Kochi": 2, "Salem": 1, "Trichy": 1}
REG_PREFIX = {"Coimbatore": "TN 38", "Tiruppur": "TN 39", "Salem": "TN 30", "Chennai": "TN 09", "Bengaluru": "KA 01",
              "Kochi": "KL 07", "Madurai": "TN 58", "Trichy": "TN 45"}

# (origin, destination, route cities) - corridors used by simulated trucks
LANES = [
    ("Coimbatore", "Chennai", ["Coimbatore", "Salem", "Chennai"]),
    ("Coimbatore", "Bengaluru", ["Coimbatore", "Bengaluru"]),
    ("Coimbatore", "Kochi", ["Coimbatore", "Kochi"]),
    ("Coimbatore", "Madurai", ["Coimbatore", "Madurai"]),
    ("Tiruppur", "Chennai", ["Tiruppur", "Salem", "Chennai"]),
    ("Chennai", "Coimbatore", ["Chennai", "Salem", "Coimbatore"]),
    ("Bengaluru", "Coimbatore", ["Bengaluru", "Coimbatore"]),
    ("Madurai", "Chennai", ["Madurai", "Trichy", "Chennai"]),
    ("Kochi", "Coimbatore", ["Kochi", "Coimbatore"]),
    ("Chennai", "Bengaluru", ["Chennai", "Bengaluru"]),
]

FORWARD_LANES = [("Coimbatore", "Chennai", 20), ("Tiruppur", "Chennai", 12), ("Coimbatore", "Bengaluru", 14), ("Tiruppur", "Bengaluru", 8),
                 ("Coimbatore", "Kochi", 10), ("Coimbatore", "Madurai", 7), ("Tiruppur", "Kochi", 4), ("Salem", "Chennai", 5),
                 ("Coimbatore", "Salem", 3), ("Chennai", "Bengaluru", 4), ("Madurai", "Chennai", 4), ("Bengaluru", "Chennai", 4),
                 ("Trichy", "Chennai", 3)]
RETURN_LANES = [("Chennai", "Coimbatore", 18), ("Bengaluru", "Coimbatore", 16), ("Kochi", "Coimbatore", 12), ("Madurai", "Coimbatore", 10),
                ("Chennai", "Tiruppur", 8), ("Trichy", "Coimbatore", 6), ("Salem", "Coimbatore", 6), ("Chennai", "Salem", 4)]

BUSINESSES = ["Kongu Textiles Pvt Ltd", "Sri Murugan Spinners", "Annapoorna Foods", "Cheran Hardware Traders", "Velan Engineering Works",
              "Nilgiri Tea Exports", "Coastal Spice Traders", "Amman Ceramics", "Bharat Lighting Co", "Sakthi Oil Mills",
              "Malabar Fresh Dairy", "Madurai Handicrafts Co-op", "Salem Steel Fabricators", "Tiruppur Knit Hub",
              "Kovai Pumps & Motors", "Deccan Cold Chain", "GreenLeaf Agro Supplies", "Pearl Packaging Works"]
DRIVERS = ["Murugan S", "Karthik R", "Selvam P", "Rajesh K", "Anand V", "Suresh M", "Prakash D", "Manoj T", "Ilango C", "Velu N", "Bala G",
           "Dinesh A", "Senthil J", "Arun B", "Gopal H", "Mohan L", "Ramesh Y", "Saravanan E", "Vijay Q", "Naveen F", "Kumar W", "Babu Z",
           "Hari O", "Siva U"]

# (weight, category, cargo, subcategory, (w_min,w_max), (density_min,density_max) kg/m3, handling, temperature, hazardous, UN, class, packaging)
CATALOG = [
    (8, "General", "Cotton yarn bales", "Textiles", (300, 2200), (110, 170), ["keep dry"], None, False, None, None, "Woven bales, shrink-wrapped"),
    (6, "General", "Knitwear cartons", "Textiles", (200, 1600), (70, 120), ["keep dry"], None, False, None, None, "Corrugated cartons on pallets"),
    (5, "General", "Steel fasteners", "Hardware", (500, 2800), (450, 700), ["heavy"], None, False, None, None, "Boxed on pallets"),
    (5, "General", "Pump spare parts", "Engineering", (250, 1800), (200, 350), ["keep dry"], None, False, None, None, "Wooden crates"),
    (4, "General", "Coir products", "Handicraft", (150, 1200), (60, 110), ["keep dry"], None, False, None, None, "Bundled and strapped"),
    (5, "Food", "Packed rice bags", "Staples", (600, 3000), (500, 650), ["keep dry"], None, False, None, None, "25 kg PP bags on pallets"),
    (3, "Food", "Tea packets", "Beverages", (150, 900), (120, 220), ["keep dry", "odor sensitive"], None, False, None, None, "Sealed cartons"),
    (3, "Food", "Dried chilli and spices", "Condiments", (120, 800), (150, 260), ["strong odor", "keep dry"], None, False, None, None, "Jute sacks in cartons"),
    (3, "Refrigerated", "Dairy products", "Dairy", (300, 2200), (250, 400), ["temperature controlled"], "2-8 C", False, None, None, "Insulated crates"),
    (3, "Refrigerated", "Frozen seafood", "Seafood", (400, 2500), (350, 500), ["temperature controlled"], "frozen -18 C", False, None, None, "Insulated boxes"),
    (2, "Refrigerated", "Fresh vegetables", "Produce", (300, 2000), (150, 250), ["temperature controlled", "ventilated"], "4-10 C", False, None, None, "Ventilated crates"),
    (2, "Hazardous", "Paint thinner (flammable liquid)", "Flammable liquid", (200, 1200), (750, 900), ["keep upright", "secure tightly"], None, True, "UN1263", "3", "UN-rated 20L steel drums on pallets"),
    (1, "Hazardous", "Industrial solvent drums", "Flammable liquid", (300, 1400), (800, 900), ["keep upright"], None, True, "UN1993", "3", "UN-rated 200L drums"),
    (1, "Hazardous", "Pool disinfectant granules", "Oxidiser", (150, 900), (900, 1100), ["keep dry"], None, True, "UN1748", "5.1", "UN-rated HDPE drums"),
    (1, "Hazardous", "Hydrochloric acid carboys", "Corrosive", (200, 1000), (1000, 1150), ["keep upright"], None, True, "UN1789", "8", "UN-rated carboys in crates"),
    (1, "Hazardous", "Compressed gas cylinders", "Non-flammable gas", (150, 900), (300, 500), ["secure tightly", "keep upright"], None, True, "UN1066", "2.2", "Cylinders in racks"),
    (1, "Hazardous", "Lab reagent mix (unclassified)", "Unclassified", (100, 500), (500, 900), [], None, True, None, None, None),
    (3, "Fragile", "Ceramic sanitaryware", "Ceramics", (400, 2000), (150, 260), ["fragile", "do not stack", "keep upright"], None, False, None, None, "Foam-lined crates"),
    (2, "Fragile", "Glassware cartons", "Glass", (200, 1200), (120, 200), ["fragile", "keep upright"], None, False, None, None, "Double-wall cartons"),
    (2, "Fragile", "Decorative lamps", "Lighting", (100, 600), (60, 110), ["fragile"], None, False, None, None, "Cartons"),
    (4, "Electronics", "LED panel lights", "Lighting", (100, 800), (80, 140), ["keep dry", "keep upright"], None, False, None, None, "Foam-protected cartons"),
    (3, "Electronics", "Motor controllers", "Industrial electronics", (100, 700), (100, 180), ["keep dry", "keep upright"], None, False, None, None, "Anti-static boxes"),
    (5, "Liquids", "Edible oil drums", "Edible oil", (500, 2500), (850, 950), ["keep upright"], None, False, None, None, "Sealed 200L drums"),
    (3, "Liquids", "Coconut oil cans", "Edible oil", (300, 1800), (850, 950), ["keep upright"], None, False, None, None, "Sealed 15L cans in cartons"),
    (3, "Oversized", "Machine frames", "Machinery", (1200, 4500), (150, 300), ["heavy", "secure tightly"], None, False, None, None, "Skidded and strapped"),
    (1, "Miscellaneous", "Unlabelled sealed boxes", None, (100, 700), (100, 300), [], None, False, None, None, None),
]


def _wchoice(rng: random.Random, weighted: list, wi: int = 0):
    total = sum(x[wi] if isinstance(x, tuple) else x for x in weighted)
    r, acc = rng.uniform(0, total), 0.0
    for x in weighted:
        acc += x[wi]
        if r <= acc:
            return x
    return weighted[-1]


def _floor_hour(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def _half_hour(dt: datetime) -> datetime:
    return dt.replace(minute=0 if dt.minute < 30 else 30, second=0, microsecond=0)


# --------------------------------------------------------------------------- trucks
def _reg(rng: random.Random, home: str) -> str:
    letters = "".join(rng.choice("ABCDEFGHJKLMNPRSTUVWXYZ") for _ in range(2))
    return f"{REG_PREFIX[home]} {letters} {rng.randint(1000, 9999)}"


def _build_truck(rng: random.Random, idx: int, status: str, ttype: str, driver: str, now: datetime) -> Truck:
    spec = VEHICLE_TYPES[ttype]
    cfg = get_settings()
    speed = round(rng.uniform(38, 55), 1)
    max_w, max_v = spec["max_weight_kg"], spec["max_volume_m3"]
    cities, weights = list(HOME_WEIGHTS), list(HOME_WEIGHTS.values())
    base = dict(id=f"TRK-{idx:03d}", truck_type=ttype, max_weight_kg=max_w, max_volume_m3=max_v, driver=driver, speed_kmh=speed,
                loaded_weight_kg=0.0, loaded_volume_m3=0.0, return_weight_kg=0.0, return_volume_m3=0.0)
    lane = rng.choice(LANES)
    o, d, via = lane
    if status == "Available":
        home = rng.choices(cities, weights)[0]
        c = coords(home)
        return Truck(**base, registration_number=_reg(rng, home), location_name=home, lat=c[0], lng=c[1], origin_city=home, destination=None,
                     return_destination=None, home_city=home, route_cities=[home], status="Available", trip_status=f"Idle - available at {home}", eta=None)
    if status == "Loading":
        c = coords(o)
        lw = round(max_w * rng.uniform(0.1, 0.4), -1)
        return Truck(**{**base, "loaded_weight_kg": lw, "loaded_volume_m3": round(min(max_v * 0.4, lw / 250), 1)}, registration_number=_reg(rng, o),
                     location_name=o, lat=c[0], lng=c[1], origin_city=o, destination=d, return_destination=o, home_city=o, route_cities=via,
                     status="Loading", trip_status=f"Loading at {o} for {d}", eta=now + timedelta(hours=1 + travel_hours(city_km(o, d), speed)))
    if status == "Unloading":
        c = coords(d)
        lw = round(max_w * rng.uniform(0.2, 0.5), -1)
        return Truck(**{**base, "loaded_weight_kg": lw, "loaded_volume_m3": round(min(max_v * 0.45, lw / 250), 1)}, registration_number=_reg(rng, o),
                     location_name=d, lat=c[0], lng=c[1], origin_city=o, destination=d, return_destination=o, home_city=o, route_cities=via,
                     status="Unloading", trip_status=f"Unloading at {d}", eta=now + timedelta(hours=cfg.unloading_hours))
    f = rng.uniform(0.15, 0.8)
    if status == "In Transit":
        pt = interpolate(coords(o), coords(d), f)
        lw = round(max_w * rng.uniform(0.25, 0.6), -1)
        lv = round(min(max_v * 0.85, max_v * rng.uniform(0.2, 0.55)), 1)
        rem = city_km(o, d) * (1 - f)
        return Truck(**{**base, "loaded_weight_kg": lw, "loaded_volume_m3": lv}, registration_number=_reg(rng, o),
                     location_name=f"Near {nearest_city(pt)[0]}", lat=pt[0], lng=pt[1], origin_city=o, destination=d, return_destination=o, home_city=o,
                     route_cities=via, status="In Transit", trip_status=f"In transit to {d}", eta=now + timedelta(hours=travel_hours(rem, speed)))
    # Returning (empty, heading home to the lane origin)
    pt = interpolate(coords(d), coords(o), f)
    rem = city_km(d, o) * (1 - f)
    return Truck(**base, registration_number=_reg(rng, o), location_name=f"Near {nearest_city(pt)[0]}", lat=pt[0], lng=pt[1], origin_city=d,
                 destination=o, return_destination=o, home_city=o, route_cities=list(reversed(via)), status="Returning",
                 trip_status=f"Returning empty to {o}", eta=now + timedelta(hours=travel_hours(rem, speed)))


def create_trucks(db, rng: random.Random, n: int, now: datetime, start_idx: int = 1) -> list:
    n_avail, n_load, n_unl, n_ret = max(1, round(n * 0.3)), max(1, round(n * 0.05)), max(1, round(n * 0.15)), max(1, round(n * 0.15))
    n_transit = max(1, n - n_avail - n_load - n_unl - n_ret)
    statuses = ["Available"] * n_avail + ["Loading"] * n_load + ["Unloading"] * n_unl + ["Returning"] * n_ret + ["In Transit"] * n_transit
    statuses = statuses[:n] + ["Available"] * max(0, n - len(statuses))
    rng.shuffle(statuses)
    mix = ["Mini Truck"] * 4 + ["LCV"] * 5 + ["Medium Truck"] * 5 + ["Heavy Truck"] * 4 + ["Reefer Truck"] * 2
    types = [mix[i % len(mix)] for i in range(n)]
    rng.shuffle(types)
    ri = [i for i, t in enumerate(types) if t == "Reefer Truck"]
    ai = [i for i, s in enumerate(statuses) if s == "Available"]
    if ri and ai and not any(statuses[i] == "Available" for i in ri):  # keep at least one reefer free for cold-chain loads
        types[ri[0]], types[ai[0]] = types[ai[0]], types[ri[0]]
    drivers = rng.sample(DRIVERS, min(n, len(DRIVERS))) + [f"Driver {i}" for i in range(len(DRIVERS) + 1, n + 1)]
    out = []
    for i in range(n):
        t = _build_truck(rng, start_idx + i, statuses[i], types[i], drivers[i], now)
        db.add(t)
        db.flush()
        ev.publish(db, ev.TRUCK_STATUS_CHANGED, {"truckId": t.id, "status": t.status, "tripStatus": t.trip_status, "simulated": True})
        out.append(t)
    return out


# --------------------------------------------------------------------------- shipments
def _make_shipment(rng: random.Random, base: datetime, return_load: bool) -> dict:
    lanes = RETURN_LANES if return_load else FORWARD_LANES
    o, d, _ = _wchoice(rng, lanes, 2)
    _, cat, name, sub, (w0, w1), (d0, d1), handling, temp, haz, un, hc, pack = _wchoice(rng, CATALOG, 0)
    weight = max(50.0, round(rng.uniform(w0, w1) / 5) * 5.0)
    volume = round(min(30.0, max(0.2, weight / rng.uniform(d0, d1))), 1)
    if return_load:
        start = _half_hour(base + timedelta(hours=rng.uniform(10, 90)))
    else:
        start = _half_hour(base + timedelta(hours=rng.uniform(1, 60)))
    end = start + timedelta(hours=rng.uniform(4, 10))
    tight = rng.random() < 0.08
    buffer_h = rng.uniform(2.5, 5) if tight else rng.uniform(14, 60)
    deadline = _half_hour(start + timedelta(hours=travel_hours(city_km(o, d)) + buffer_h))
    return {
        "business_name": rng.choice(BUSINESSES), "cargo_name": name, "category": cat, "subcategory": sub, "weight_kg": weight, "volume_m3": volume,
        "origin": o, "destination": d, "pickup_start": start, "pickup_end": _half_hour(end), "delivery_deadline": deadline, "handling": list(handling),
        "temperature_req": temp, "hazardous": haz, "un_number": un, "hazard_class": hc, "packaging": pack, "return_load": return_load,
    }


def create_shipments(db, rng: random.Random, n_forward: int, n_return: int, base: datetime) -> list:
    out = []
    for is_return, n in ((False, n_forward), (True, n_return)):
        for _ in range(n):
            out.append(create_shipment(db, _make_shipment(rng, base, is_return)))
    return out


# --------------------------------------------------------------------------- dataset management
def has_data(db) -> bool:
    return db.query(Truck.id).first() is not None or db.query(Shipment.id).first() is not None


def reset_all(db) -> dict:
    counts = {}
    for name, model in (("events", EventLog), ("returnMatches", ReturnMatch), ("assignments", Assignment), ("groups", ConsolidationGroup),
                        ("shipments", Shipment), ("trucks", Truck), ("meta", Meta)):
        counts[name] = db.query(model).delete()
    db.commit()
    return counts


def generate_dataset(db, seed: Optional[int] = None, trucks: int = 20, shipments: int = 60, return_loads: int = 14,
                     replace: bool = False, count: Optional[int] = None, run_engines: bool = True,
                     start_time: Optional[datetime] = None) -> dict:
    cfg = get_settings()
    seed = cfg.default_sim_seed if seed is None else seed
    base = _floor_hour(start_time or utcnow())
    removed = reset_all(db) if replace else None
    existing_trucks = db.query(Truck).count()
    existing_ships = db.query(Shipment).count()
    if existing_trucks == 0 and existing_ships == 0:
        mode = "full"
    else:
        mode = "incremental"
    if mode == "full":
        rng = random.Random(seed)
        t = create_trucks(db, rng, trucks, base)
        s = create_shipments(db, rng, shipments, return_loads, base)
        created = {"trucks": len(t), "shipments": len(s) - return_loads, "returnLoads": return_loads}
        message = f"Generated {len(t)} trucks and {len(s)} shipment requests ({return_loads} return cargo) with seed {seed}."
    else:
        n = count or 0
        if n:
            rng = random.Random(seed * 1_000_003 + existing_ships)
            n_ret = round(n * 0.2)
            s = create_shipments(db, rng, n - n_ret, n_ret, base)
            created = {"trucks": 0, "shipments": n - n_ret, "returnLoads": n_ret}
            message = f"Dataset already exists - appended {n} new shipment requests (no trucks duplicated)."
        else:
            created = {"trucks": 0, "shipments": 0, "returnLoads": 0}
            message = "Dataset already exists - nothing generated. Pass replace=true to regenerate it, or count=N to append N shipments."
    meta = db.get(Meta, "simulation")
    info = {"seed": seed, "mode": mode, "generatedAt": iso_z(utcnow()), "created": created}
    if meta:
        meta.value = info
    else:
        db.add(Meta(key="simulation", value=info))
    db.commit()
    engines = None
    if run_engines and any(created.values()):
        from app.services.consolidation_engine import run_consolidation
        from app.services.return_matching_engine import find_return_loads

        now = base if start_time else None
        groups = run_consolidation(db, now=now)
        matches = find_return_loads(db, now=now)
        engines = {"consolidationGroups": len(groups), "returnLoadMatches": len(matches)}
    return {"success": True, "message": message, "seed": seed, "mode": mode, "replaced": removed, "created": created,
            "totals": {"trucks": db.query(Truck).count(), "shipments": db.query(Shipment).count()}, "engines": engines,
            "note": "All data is simulated: city-level coordinates, invented businesses/drivers, estimated distances."}


# --------------------------------------------------------------------------- tick (event-driven)
def _status(db, t: Truck, counters: dict, **fields) -> None:
    ev.publish(db, ev.TRUCK_STATUS_CHANGED, {"truckId": t.id, **fields})
    counters["statusChanges"] += 1


def _ship_update(db, s: Shipment, status: str, counters: dict) -> None:
    ev.publish(db, ev.SHIPMENT_UPDATED, {"shipmentId": s.id, "status": status})
    counters["shipmentsUpdated"] += 1


def _truck_shipments(db, truck_id: str) -> tuple:
    ret_ids: set = set()
    for a in db.query(Assignment).filter(Assignment.truck_id == truck_id, Assignment.kind == "return", Assignment.status.in_(["Confirmed", "In Transit"])).all():
        ret_ids |= set(a.shipment_ids or [])
    mine = db.query(Shipment).filter(Shipment.truck_id == truck_id, Shipment.status.in_(["Assigned", "In Transit"])).all()
    return [s for s in mine if s.id not in ret_ids], [s for s in mine if s.id in ret_ids]


def _complete(db, truck_id: str, kind: str) -> None:
    for a in db.query(Assignment).filter(Assignment.truck_id == truck_id, Assignment.kind == kind, Assignment.status.in_(["Confirmed", "In Transit"])).all():
        a.status = "Completed"


def tick(db, minutes: int = 30, new_shipments: int = 0, seed: Optional[int] = None, now: Optional[datetime] = None) -> dict:
    """Advance the simulation by `minutes`. Emits events; the consumer applies them to stored state."""
    cfg = get_settings()
    now = now or utcnow()
    c = {"statusChanges": 0, "shipmentsUpdated": 0, "trucksMoved": 0, "locationUpdates": 0}
    for t in db.query(Truck).order_by(Truck.id).all():
        if t.status == "Available":
            continue
        if t.status == "Loading":
            fwd, _ = _truck_shipments(db, t.id)
            if not t.destination:
                _status(db, t, c, status="Available", tripStatus=f"Idle - available at {t.location_name}")
                continue
            o = coords(t.origin_city) if t.origin_city else (t.lat, t.lng)
            rem = city_km(t.origin_city or t.location_name, t.destination)
            ev.publish(db, ev.TRUCK_LOCATION_UPDATED, {"truckId": t.id, "lat": o[0], "lng": o[1], "locationName": t.origin_city or t.location_name,
                                                      "eta": iso_z(now + timedelta(hours=travel_hours(rem, t.speed_kmh)))})
            _status(db, t, c, status="In Transit", tripStatus=f"In transit to {t.destination}")
            for s in fwd:
                if s.status == "Assigned":
                    _ship_update(db, s, "In Transit", c)
            continue
        if t.status in ("In Transit", "Returning"):
            target = t.destination if t.status == "In Transit" else (t.destination or t.return_destination)
            dest = coords(target) if target else None
            if dest is None:
                _status(db, t, c, status="Available", tripStatus="Idle", destination=None)
                continue
            step = (t.speed_kmh or cfg.avg_speed_kmh) * (minutes / 60) / cfg.route_multiplier
            new = move_towards((t.lat, t.lng), dest, step)
            if haversine_km(new, dest) < 0.5:  # arrived
                ev.publish(db, ev.TRUCK_LOCATION_UPDATED, {"truckId": t.id, "lat": dest[0], "lng": dest[1], "locationName": target, "eta": None})
                c["trucksMoved"] += 1
                fwd, ret = _truck_shipments(db, t.id)
                if t.status == "In Transit":
                    for s in fwd:
                        _ship_update(db, s, "Delivered", c)
                    _complete(db, t.id, "forward")
                    _status(db, t, c, status="Unloading", tripStatus=f"Unloading at {target}", loadedWeightKg=0.0, loadedVolumeM3=0.0,
                            eta=iso_z(now + timedelta(hours=cfg.unloading_hours)))
                else:
                    for s in ret:
                        _ship_update(db, s, "Delivered", c)
                    _complete(db, t.id, "return")
                    _status(db, t, c, status="Available", tripStatus=f"Idle - available at {target}", destination=None, returnDestination=None,
                            loadedWeightKg=0.0, loadedVolumeM3=0.0, returnWeightKg=0.0, returnVolumeM3=0.0, routeCities=[target], originCity=target, eta=None)
            else:
                rem = haversine_km(new, dest) * cfg.route_multiplier
                ev.publish(db, ev.TRUCK_LOCATION_UPDATED, {"truckId": t.id, "lat": new[0], "lng": new[1], "locationName": f"Near {nearest_city(new)[0]}",
                                                          "eta": iso_z(now + timedelta(hours=travel_hours(rem, t.speed_kmh)))})
                c["trucksMoved"] += 1
                c["locationUpdates"] += 1
            continue
        if t.status == "Unloading":
            home = t.return_destination or t.home_city
            if home and home != t.location_name:
                _, ret = _truck_shipments(db, t.id)
                onboard_w, onboard_v = t.return_weight_kg, t.return_volume_m3
                _status(db, t, c, status="Returning", destination=home, returnDestination=home, originCity=t.location_name, routeCities=[t.location_name, home],
                        tripStatus=f"Returning to {home}" + (f" with {len(ret)} return load(s)" if ret else " empty"), loadedWeightKg=onboard_w,
                        loadedVolumeM3=onboard_v, eta=iso_z(now + timedelta(hours=travel_hours(city_km(t.location_name, home), t.speed_kmh))))
                for s in ret:
                    if s.status == "Assigned":
                        _ship_update(db, s, "In Transit", c)
            else:
                _status(db, t, c, status="Available", tripStatus=f"Idle - available at {t.location_name}", destination=None, returnDestination=None,
                        loadedWeightKg=0.0, loadedVolumeM3=0.0, eta=None)
    created = 0
    if new_shipments:
        rng = random.Random((seed if seed is not None else cfg.default_sim_seed) * 7_919 + db.query(Shipment).count())
        created = len(create_shipments(db, rng, new_shipments, 0, _floor_hour(now)))
    db.commit()
    return {"success": True, "advancedMinutes": minutes, "trucksMoved": c["trucksMoved"], "locationUpdates": c["locationUpdates"],
            "statusChanges": c["statusChanges"], "shipmentsUpdated": c["shipmentsUpdated"], "newShipments": created,
            "message": "Simulated state advanced via events (positions are interpolated between city coordinates, not GPS)."}
