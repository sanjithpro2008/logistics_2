"""Live fleet, availability search, tracker updates and the admin console."""
from __future__ import annotations

import dataclasses
from datetime import timedelta

from helpers import BASE, api_ship, make_ship, make_truck, returning_truck

API = "/api/v1"


# ----------------------------------------------------------------------------- live fleet
def test_live_fleet_reports_movement_states(client, db):
    make_truck(db)                                                   # TRK-001 parked, free
    returning_truck(db)                                              # TRK-002 coming back empty
    make_truck(db, status="In Transit", destination="Chennai", loaded_weight_kg=500.0, loaded_volume_m3=3.0,
               route_cities=["Coimbatore", "Chennai"], trip_status="In Transit")  # TRK-003 moving with a shipment

    r = client.get(f"{API}/fleet/live")
    assert r.status_code == 200
    body = r.json()
    by_id = {t["id"]: t for t in body["trucks"]}

    assert by_id["TRK-001"]["phase"] == "idle" and by_id["TRK-001"]["canTakeMoreLoad"] is True
    assert by_id["TRK-002"]["emptyRun"] is True and by_id["TRK-002"]["movementState"].startswith("Returning empty")
    assert by_id["TRK-003"]["movementState"] == "Moving with shipment"
    assert by_id["TRK-003"]["spaceLeftKg"] == by_id["TRK-003"]["totalCapacityKg"] - 500.0

    s = body["summary"]
    assert s["total"] == 3 and s["parkedFree"] == 1 and s["returningEmpty"] == 1 and s["movingWithShipment"] == 1


def test_live_fleet_filters(client, db):
    make_truck(db)
    returning_truck(db)
    r = client.get(f"{API}/fleet/live", params={"empty_run": True})
    assert [t["id"] for t in r.json()["trucks"]] == ["TRK-002"]
    assert client.get(f"{API}/fleet/live", params={"phase": "nonsense"}).status_code == 422


# ----------------------------------------------------------------------------- tracker updates
def test_location_ping_moves_the_truck(client, db):
    make_truck(db)
    r = client.post(f"{API}/trucks/TRK-001/location", json={"lat": 11.6643, "lng": 78.1460, "speedKmh": 52})
    assert r.status_code == 200
    t = r.json()["truck"]
    assert abs(t["location"]["lat"] - 11.6643) < 1e-3
    assert t["locationName"] == "Salem"


def test_location_ping_rejects_bad_coordinates(client, db):
    make_truck(db)
    assert client.post(f"{API}/trucks/TRK-001/location", json={"lat": 123, "lng": 77}).status_code == 422
    assert client.post(f"{API}/trucks/TRK-404/location", json={"lat": 11, "lng": 77}).status_code == 404


def test_device_key_is_enforced_when_configured(client, db, monkeypatch):
    from app.api.routes import fleet as fleet_routes

    make_truck(db)
    cfg = dataclasses.replace(fleet_routes.get_settings(), tracker_api_key="secret-key")
    monkeypatch.setattr(fleet_routes, "get_settings", lambda: cfg)
    body = {"lat": 11.1, "lng": 77.0}
    assert client.post(f"{API}/trucks/TRK-001/location", json=body).status_code == 401
    assert client.post(f"{API}/trucks/TRK-001/location", json=body, headers={"X-Device-Key": "wrong"}).status_code == 401
    assert client.post(f"{API}/trucks/TRK-001/location", json=body, headers={"X-Device-Key": "secret-key"}).status_code == 200


def test_status_update_sets_cargo_and_phase(client, db):
    make_truck(db)
    r = client.post(f"{API}/trucks/TRK-001/status", json={"status": "In Transit", "loadedWeightKg": 800, "loadedVolumeM3": 4, "destination": "Chennai"})
    assert r.status_code == 200, r.text
    t = r.json()["truck"]
    assert t["status"] == "In Transit" and t["hasCargo"] is True and t["destination"] == "Chennai"


def test_status_update_rejects_overload_and_missing_destination(client, db):
    make_truck(db)
    over = client.post(f"{API}/trucks/TRK-001/status", json={"status": "Loading", "loadedWeightKg": 999999})
    assert over.status_code == 422 and over.json()["error"]["code"] == "CAPACITY_EXCEEDED"
    nodest = client.post(f"{API}/trucks/TRK-001/status", json={"status": "In Transit", "loadedWeightKg": 100})
    assert nodest.status_code == 422 and nodest.json()["error"]["code"] == "DESTINATION_REQUIRED"


# ----------------------------------------------------------------------------- availability search
def test_availability_finds_free_truck_and_hides_small_ones(client, db):
    make_truck(db, truck_type="Mini Truck")                          # 1500 kg
    make_truck(db, truck_type="Heavy Truck")                         # 16000 kg
    r = client.get(f"{API}/availability/search", params={"from": "Coimbatore", "to": "Chennai"})
    assert r.status_code == 200
    assert r.json()["count"] == 2 and all(x["kind"] == "free" for x in r.json()["results"])

    r = client.get(f"{API}/availability/search", params={"from": "Coimbatore", "to": "Chennai", "weightKg": 5000})
    body = r.json()
    assert [x["truckId"] for x in body["results"]] == ["TRK-002"] and body["hiddenTooSmall"] == 1


def test_availability_includes_empty_return_trucks(client, db):
    returning_truck(db)                                              # Chennai -> Coimbatore, empty
    r = client.get(f"{API}/availability/search", params={"from": "Salem", "to": "Coimbatore"})
    kinds = [x["kind"] for x in r.json()["results"]]
    assert kinds == ["empty_return"]


def test_availability_validates_cities(client, db):
    assert client.get(f"{API}/availability/search", params={"from": "Atlantis"}).status_code == 422
    same = client.get(f"{API}/availability/search", params={"from": "Salem", "to": "Salem"})
    assert same.status_code == 422 and same.json()["error"]["code"] == "SAME_CITY"
    bad = client.get(f"{API}/availability/search", params={"from": "Salem", "kind": "teleport"})
    assert bad.status_code == 422


# ----------------------------------------------------------------------------- admin: queue and urgency
def test_admin_queue_is_sorted_by_urgency(client, db):
    kw = dict(origin="Coimbatore", destination="Tiruppur")
    make_ship(db, cargo_name="relaxed", delivery_deadline=BASE + timedelta(hours=48), **kw)
    make_ship(db, cargo_name="tight", delivery_deadline=BASE + timedelta(hours=7), **kw)
    make_ship(db, cargo_name="soonish", delivery_deadline=BASE + timedelta(hours=20), **kw)

    r = client.get(f"{API}/admin/loads")
    assert r.status_code == 200
    names = [x["cargoName"] for x in r.json()["loads"]]
    levels = [x["urgency"]["level"] for x in r.json()["loads"]]
    assert names == ["tight", "soonish", "relaxed"]
    assert levels == ["Critical", "High", "Normal"]

    only = client.get(f"{API}/admin/loads", params={"urgency": "critical"}).json()
    assert only["count"] == 1 and only["loads"][0]["cargoName"] == "tight"


def test_admin_overview_counts(client, db):
    make_truck(db)
    make_ship(db, origin="Coimbatore", destination="Tiruppur", delivery_deadline=BASE + timedelta(hours=7))
    body = client.get(f"{API}/admin/overview").json()
    assert body["currency"] == "INR"
    assert body["summary"]["openLoads"] == 1 and body["summary"]["criticalLoads"] == 1 and body["summary"]["parkedFree"] == 1


# ----------------------------------------------------------------------------- admin: suggest, assign, release, delete
def test_admin_suggestions_rank_trucks(client, db):
    make_truck(db)
    s = make_ship(db)
    r = client.get(f"{API}/admin/loads/{s.id}/suggestions")
    assert r.status_code == 200
    body = r.json()
    assert body["blocked"] is False and body["suggestions"]
    assert body["suggestions"][0]["truckId"] == "TRK-001" and body["suggestions"][0]["kind"] == "forward"
    assert client.get(f"{API}/admin/loads/SHP-999/suggestions").status_code == 404


def test_admin_assign_then_release(client, db):
    make_truck(db)
    s = make_ship(db)

    r = client.post(f"{API}/admin/assign", json={"truckId": "TRK-001", "shipmentId": s.id})
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "forward"
    assert client.get(f"{API}/shipments/{s.id}").json()["shipmentStatus"] == "Assigned"
    assert client.get(f"{API}/trucks/TRK-001").json()["status"] == "Loading"

    # the same load cannot be assigned twice
    again = client.post(f"{API}/admin/assign", json={"truckId": "TRK-001", "shipmentId": s.id})
    assert again.status_code == 409

    rel = client.post(f"{API}/admin/trucks/TRK-001/release", json={"reason": "test"})
    assert rel.status_code == 200, rel.text
    assert rel.json()["freedShipments"] == [s.id] and rel.json()["parked"] is True
    assert client.get(f"{API}/trucks/TRK-001").json()["status"] == "Available"
    assert client.get(f"{API}/shipments/{s.id}").json()["shipmentStatus"] == "Available"

    # nothing left to release
    assert client.post(f"{API}/admin/trucks/TRK-001/release").status_code == 409


def test_admin_assign_unknown_ids(client, db):
    make_truck(db)
    assert client.post(f"{API}/admin/assign", json={"truckId": "TRK-001", "shipmentId": "SHP-999"}).status_code == 404
    s = make_ship(db)
    assert client.post(f"{API}/admin/assign", json={"truckId": "TRK-999", "shipmentId": s.id}).status_code == 404


def test_auto_assign_preview_changes_nothing_then_assigns(client, db):
    make_truck(db)
    s = make_ship(db)

    preview = client.post(f"{API}/admin/auto-assign", json={}).json()
    assert preview["dryRun"] is True and preview["counts"].get("proposed") == 1
    assert client.get(f"{API}/shipments/{s.id}").json()["shipmentStatus"] == "Available"

    done = client.post(f"{API}/admin/auto-assign", json={"dryRun": False}).json()
    assert done["counts"].get("assigned") == 1
    assert client.get(f"{API}/shipments/{s.id}").json()["shipmentStatus"] == "Assigned"


def test_auto_assign_preview_does_not_double_book_one_truck(client, db):
    make_truck(db, truck_type="Mini Truck")                          # 1500 kg
    make_ship(db, weight_kg=1000.0, volume_m3=4.0)
    make_ship(db, weight_kg=1000.0, volume_m3=4.0)
    res = client.post(f"{API}/admin/auto-assign", json={}).json()
    assert res["counts"].get("proposed") == 1 and res["counts"].get("no_truck") == 1


def test_delete_truck_rules(client, db):
    make_truck(db)
    make_truck(db)
    s = make_ship(db)
    client.post(f"{API}/admin/assign", json={"truckId": "TRK-001", "shipmentId": s.id})

    busy = client.delete(f"{API}/admin/trucks/TRK-001")
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "TRUCK_HAS_OPEN_BOOKINGS"

    ok = client.delete(f"{API}/admin/trucks/TRK-002")
    assert ok.status_code == 200
    assert client.get(f"{API}/trucks/TRK-002").status_code == 404
    assert client.delete(f"{API}/admin/trucks/TRK-002").status_code == 404


def test_admin_key_is_enforced_when_configured(client, db, monkeypatch):
    from app.api.routes import admin as admin_routes

    cfg = dataclasses.replace(admin_routes.get_settings(), admin_api_key="adm")
    monkeypatch.setattr(admin_routes, "get_settings", lambda: cfg)
    assert client.get(f"{API}/admin/loads").status_code == 401
    assert client.get(f"{API}/admin/loads", headers={"X-Admin-Key": "adm"}).status_code == 200


# ----------------------------------------------------------------------------- add truck / add shipment (frontend forms)
def test_add_truck_then_it_shows_up_live_and_in_search(client, db):
    r = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Salem", "driver": "Ravi"})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    live = {t["id"]: t for t in client.get(f"{API}/fleet/live").json()["trucks"]}
    assert live[tid]["phase"] == "idle"
    found = client.get(f"{API}/availability/search", params={"from": "Salem"}).json()
    assert tid in [x["truckId"] for x in found["results"]]


def test_add_shipment_via_api_lands_in_the_admin_queue(client, db):
    r = client.post(f"{API}/shipments", json=api_ship())
    assert r.status_code in (200, 201), r.text
    ids = [x["id"] for x in client.get(f"{API}/admin/loads").json()["loads"]]
    assert r.json().get("id") in ids or len(ids) == 1
