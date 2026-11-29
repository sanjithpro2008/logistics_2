"""Truck profile fields (company, model, own weight / space limits), duplicate number plates and the column migration."""
from __future__ import annotations

from sqlalchemy import create_engine, inspect, text

from app.database.database import _add_missing_columns

API = "/api/v1"


def test_truck_keeps_the_transporters_own_details(client):
    r = client.post(f"{API}/trucks", json={
        "truckType": "LCV", "locationName": "Salem", "driver": "Ravi", "registrationNumber": "tn 38 ab 1234",
        "company": "  Tata ", "model": "Ace Gold", "maxWeightKg": 2800, "maxVolumeM3": 14.5,
    })
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["registrationNumber"] == "TN 38 AB 1234"                 # stored upper-case
    assert t["company"] == "Tata" and t["model"] == "Ace Gold"        # trimmed
    assert t["totalCapacityKg"] == 2800 and t["totalVolumeM3"] == 14.5  # the driver's figures, not the class default

    live = {x["id"]: x for x in client.get(f"{API}/fleet/live").json()["trucks"]}
    assert live[t["id"]]["company"] == "Tata" and live[t["id"]]["spaceLeftKg"] == 2800


def test_company_and_model_are_optional(client):
    t = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Salem"}).json()
    assert t["company"] == "" and t["model"] == ""
    blank = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Salem", "company": "   "}).json()
    assert blank["company"] == ""


def test_duplicate_number_plate_is_refused_whatever_the_spacing(client):
    first = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Salem", "registrationNumber": "TN 38 AB 1234"})
    assert first.status_code == 201
    for plate in ("TN38AB1234", "tn-38-ab-1234", " TN 38 AB 1234 "):
        dup = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Salem", "registrationNumber": plate})
        assert dup.status_code == 409, plate
        assert dup.json()["error"]["code"] == "DUPLICATE_REGISTRATION"
    other = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Salem", "registrationNumber": "TN 38 AB 9999"})
    assert other.status_code == 201
    assert len(client.get(f"{API}/trucks").json()) == 2             # the refused ones were not saved


def test_trucks_without_a_plate_still_get_distinct_simulated_ones(client):
    a = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Salem"}).json()
    b = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Salem"}).json()
    assert a["registrationNumber"] != b["registrationNumber"]


def test_older_database_gets_the_new_columns():
    eng = create_engine("sqlite://")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE trucks (id VARCHAR(20) PRIMARY KEY, registration_number VARCHAR(30))"))
    _add_missing_columns(eng)
    assert {"company", "model"} <= {c["name"] for c in inspect(eng).get_columns("trucks")}
    _add_missing_columns(eng)                                        # running it again changes nothing and does not fail
