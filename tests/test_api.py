from datetime import timedelta

import pytest

from helpers import BASE, api_ship

API = "/api/v1"


def _post_ship(client, **over):
    r = client.post(f"{API}/shipments", json=api_ship(**over))
    assert r.status_code == 201, r.text
    return r.json()


def _scenario(client, n=3):
    """Empty dataset + one available LCV in Coimbatore + n compatible Coimbatore->Chennai shipments."""
    assert client.post(f"{API}/simulation/reset").status_code == 200
    r = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Coimbatore", "registrationNumber": "TN 38 AB 1234"})
    assert r.status_code == 201, r.text
    truck = r.json()
    ships = [_post_ship(client, businessName=f"Biz {i}") for i in range(n)]
    return truck, ships


# --------------------------------------------------------------------------- basics
def test_health_reports_local_simulated_streaming(client):
    r = client.get(f"{API}/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["streaming"]["activeMode"] == "local-simulated"
    assert body["streaming"]["isCondense"] is False
    assert "NOT connected to Condense" in body["streaming"]["note"]


def test_cors_allows_the_frontend_dev_servers(client):
    for origin in ("http://localhost:5173", "http://localhost:3000"):
        r = client.get(f"{API}/health", headers={"Origin": origin})
        assert r.headers.get("access-control-allow-origin") == origin


def test_structured_errors(client):
    r = client.get(f"{API}/trucks/TRK-NOPE")
    assert r.status_code == 404
    body = r.json()
    assert body["success"] is False and body["error"]["code"] == "NOT_FOUND" and body["message"]
    r = client.get(f"{API}/shipments/SHP-NOPE")
    assert r.status_code == 404
    r = client.get(f"{API}/trucks/matches")
    assert r.status_code == 422 and r.json()["error"]["code"] == "MISSING_PARAMETER"


# --------------------------------------------------------------------------- simulation
def test_generate_sample_data_matches_the_spec_and_does_not_duplicate(client):
    r = client.post(f"{API}/simulation/generate", json={"seed": 7, "replace": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] and body["totals"]["trucks"] == 20
    assert 50 <= body["totals"]["shipments"] <= 100
    trucks = client.get(f"{API}/trucks").json()
    ships = client.get(f"{API}/shipments").json()
    assert len(trucks) == 20 and len(ships) == body["totals"]["shipments"]
    assert len({s["pickupLocation"] for s in ships} | {s["destination"] for s in ships}) >= 5   # >= 5 cities
    assert any(s["returnLoad"] for s in ships)
    assert len({s["businessName"] for s in ships}) > 5
    assert {t["status"] for t in trucks} >= {"Available", "In Transit"}
    assert all(t["loadedWeightKg"] <= t["totalCapacityKg"] and t["loadedVolumeM3"] <= t["totalVolumeM3"] for t in trucks)

    again = client.post(f"{API}/simulation/generate", json={})  # no replace: must NOT duplicate
    assert again.status_code == 200
    assert again.json()["created"] == {"trucks": 0, "shipments": 0, "returnLoads": 0}
    assert len(client.get(f"{API}/trucks").json()) == 20
    assert len(client.get(f"{API}/shipments").json()) == len(ships)


def test_generation_is_deterministic_for_a_seed(client):
    payload = {"seed": 11, "replace": True, "run_engines": False, "start_time": "2030-01-06T08:00:00Z"}

    def snapshot():
        assert client.post(f"{API}/simulation/generate", json=payload).status_code == 200
        ships = [{k: s[k] for k in ("id", "businessName", "cargoName", "category", "weightKg", "volumeM3", "pickupLocation", "destination",
                                    "pickupAt", "deliveryDeadline", "compatibilityStatus")} for s in client.get(f"{API}/shipments").json()]
        trucks = [{k: t[k] for k in ("id", "registrationNumber", "truckType", "status", "totalCapacityKg", "loadedWeightKg", "locationName")}
                  for t in client.get(f"{API}/trucks").json()]
        return ships, trucks

    first = snapshot()
    assert first == snapshot()  # same seed -> identical dataset
    assert client.post(f"{API}/simulation/generate", json={**payload, "seed": 12}).status_code == 200
    other = [(s["cargoName"], s["weightKg"], s["pickupLocation"]) for s in client.get(f"{API}/shipments").json()]
    assert other != [(s["cargoName"], s["weightKg"], s["pickupLocation"]) for s in first[0]]  # different seed -> different dataset


def test_generated_data_is_internally_consistent(client):
    client.post(f"{API}/simulation/generate", json={"seed": 3, "replace": True})
    for s in client.get(f"{API}/shipments").json():
        assert s["pickupAt"] <= s["pickupWindowEnd"] and s["pickupAt"] < s["deliveryDeadline"]
        assert s["pickupLocation"] != s["destination"]
        if s["hazardous"] and s["unNumber"] is None:
            assert s["compatibilityStatus"] in ("REVIEW_REQUIRED", "BLOCKED") and s["shipmentStatus"] == "Pending"


def test_reset_clears_everything(client):
    client.post(f"{API}/simulation/generate", json={"seed": 1, "replace": True})
    r = client.post(f"{API}/simulation/reset")
    assert r.status_code == 200 and r.json()["success"]
    assert client.get(f"{API}/trucks").json() == [] and client.get(f"{API}/shipments").json() == []
    assert client.get(f"{API}/consolidation/groups").json() == []


def test_tick_advances_state_through_events(client):
    client.post(f"{API}/simulation/generate", json={"seed": 5, "replace": True, "run_engines": False})
    before = {t["id"]: (t["location"]["lat"], t["location"]["lng"], t["status"]) for t in client.get(f"{API}/trucks").json()}
    r = client.post(f"{API}/simulation/tick", json={"minutes": 60, "new_shipments": 2})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] and body["newShipments"] == 2 and body["trucksMoved"] + body["statusChanges"] > 0
    after = {t["id"]: (t["location"]["lat"], t["location"]["lng"], t["status"]) for t in client.get(f"{API}/trucks").json()}
    assert before != after
    ev = client.get(f"{API}/simulation/events", params={"limit": 200}).json()
    types = {e["type"] for e in ev["events"]}
    assert "TRUCK_LOCATION_UPDATED" in types or "TRUCK_STATUS_CHANGED" in types
    assert ev["streaming"]["activeMode"] == "local-simulated"
    assert client.get(f"{API}/simulation/events", params={"type": "SHIPMENT_CREATED"}).json()["events"]


# --------------------------------------------------------------------------- trucks & shipments
def test_create_truck_and_capacity_validation(client):
    ok = client.post(f"{API}/trucks", json={"truckType": "Medium Truck", "locationName": "Madurai", "loadedWeightKg": 2000})
    assert ok.status_code == 201
    t = ok.json()
    assert t["status"] == "Available" and t["totalCapacityKg"] == 9000 and t["remainingCapacityKg"] == 7000
    assert client.get(f"{API}/trucks/{t['id']}").json()["registrationNumber"]
    over = client.post(f"{API}/trucks", json={"truckType": "Mini Truck", "locationName": "Madurai", "loadedWeightKg": 99999})
    assert over.status_code == 422 and over.json()["success"] is False
    assert client.post(f"{API}/trucks", json={"truckType": "Spaceship", "locationName": "Madurai"}).status_code == 422
    assert client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Atlantis"}).status_code == 422


def test_create_shipment_is_screened_and_listed(client):
    s = _post_ship(client)
    assert s["id"].startswith("SHP-") and s["shipmentStatus"] == "Available" and s["status"] == "Approved"
    assert s["compatibilityStatus"] == "APPROVED_FOR_REVIEW"
    assert client.get(f"{API}/shipments/{s['id']}").json()["id"] == s["id"]
    assert [x["id"] for x in client.get(f"{API}/shipments", params={"status": "Available"}).json()] == [s["id"]]


def test_frontend_style_keys_are_accepted(client):
    body = {"businessName": "Sakthi Oil Mills", "cargoName": "Edible oil drums", "category": "Liquids", "weightKg": 900, "volumeM3": 1.1,
            "pickupLocation": "Coimbatore", "destination": "Kochi", "pickupAt": BASE.isoformat(),
            "deliveryDeadline": (BASE + timedelta(hours=40)).isoformat(), "handling": "keep upright", "packaging": "Sealed 200L drums"}
    r = client.post(f"{API}/shipments", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["handlingRequirements"] == ["keep upright"] and r.json()["pickupLocation"] == "Coimbatore"


@pytest.mark.parametrize("over", [
    {"weightKg": 0}, {"weightKg": -5}, {"volumeM3": 0}, {"weightKg": 10_000_000}, {"origin": "Atlantis"},
    {"destination": "Coimbatore"},                                  # origin == destination
    {"deliveryDeadline": (BASE - timedelta(hours=1)).isoformat()},  # deadline before pickup
    {"businessName": ""},
])
def test_invalid_shipments_are_rejected(client, over):
    r = client.post(f"{API}/shipments", json=api_ship(**over))
    assert r.status_code == 422
    body = r.json()
    assert body["success"] is False and body["error"]["code"] == "VALIDATION_ERROR" and body["message"]


def test_missing_required_fields_are_rejected(client):
    r = client.post(f"{API}/shipments", json={"businessName": "X"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unknown_cargo_category_is_held_for_review(client):
    s = _post_ship(client, category="Gadgets", cargoName="Mystery crate", packaging=None, handlingRequirements=[])
    assert s["compatibilityStatus"] == "REVIEW_REQUIRED"
    assert s["shipmentStatus"] == "Pending" and s["status"] == "Safety Review"


def test_unclassified_hazardous_cargo_is_held_for_review(client):
    s = _post_ship(client, category="Hazardous", cargoName="Lab reagent mix", hazardous=True, packaging=None, handlingRequirements=[])
    assert s["compatibilityStatus"] == "REVIEW_REQUIRED" and s["shipmentStatus"] == "Pending"


def test_delete_shipment_cancels_it(client):
    s = _post_ship(client)
    r = client.delete(f"{API}/shipments/{s['id']}")
    assert r.status_code == 200 and r.json()["status"] == "Cancelled"
    assert client.get(f"{API}/shipments").json() == []
    assert client.get(f"{API}/shipments/{s['id']}").json()["shipmentStatus"] == "Cancelled"
    assert client.delete(f"{API}/shipments/SHP-NOPE").status_code == 404


def test_assigned_shipment_cannot_be_deleted(client):
    truck, ships = _scenario(client, n=1)
    assert client.post(f"{API}/assignments", json={"truck_id": truck["id"], "shipment_ids": [ships[0]["id"]]}).status_code == 201
    r = client.delete(f"{API}/shipments/{ships[0]['id']}")
    assert r.status_code == 409 and r.json()["error"]["code"] == "SHIPMENT_NOT_CANCELLABLE"


# --------------------------------------------------------------------------- safety
def test_safety_check_for_selected_shipments(client):
    client.post(f"{API}/simulation/reset")
    rice = _post_ship(client, category="Food", cargoName="Packed rice bags", packaging="25 kg bags")
    thinner = _post_ship(client, category="Hazardous", cargoName="Paint thinner", hazardous=True, unNumber="UN1263", hazardClass="3",
                         packaging="UN-rated drums", handlingRequirements=["keep upright"])
    r = client.post(f"{API}/safety/check", json={"shipment_ids": [rice["id"], thinner["id"]]})
    assert r.status_code == 200
    (res,) = r.json()
    assert res["status"] == "BLOCKED" and res["passes"] is False and res["result"] == "Blocked"
    assert res["reasons"] and res["warnings"] and res["requiredActions"]
    alone = client.post(f"{API}/safety/check", json={"shipment_ids": [rice["id"]]}).json()[0]
    assert alone["status"] == "APPROVED_FOR_REVIEW"


def test_safety_check_validation(client):
    assert client.post(f"{API}/safety/check", json={"shipment_ids": []}).status_code == 422
    assert client.post(f"{API}/safety/check", json={"shipment_ids": ["SHP-NOPE"]}).status_code == 404
    assert client.post(f"{API}/safety/check", json={"group_id": "GRP-NOPE"}).status_code == 404
    assert client.post(f"{API}/safety/check", json={"group_id": "G", "shipment_ids": ["S"]}).status_code == 422


# --------------------------------------------------------------------------- end-to-end flow
def test_consolidation_costs_matching_and_assignment_flow(client):
    truck, ships = _scenario(client)
    ids = {s["id"] for s in ships}

    groups = client.post(f"{API}/consolidation/run").json()
    rec = [g for g in groups if g["status"] == "Recommended"]
    assert len(rec) == 1
    g = rec[0]
    assert set(g["shipmentIds"]) == ids and g["safetyStatus"] == "Approved" and g["potentialSavings"] > 0
    assert g["suggestedTruckId"] == truck["id"] and g["reasoning"] and g["distanceNote"]
    assert client.get(f"{API}/consolidation/groups").json()[0]["id"] == g["id"]
    detail = client.get(f"{API}/consolidation/groups/{g['id']}").json()
    assert len(detail["shipments"]) == 3 and detail["screening"]["status"] == "APPROVED_FOR_REVIEW"
    assert client.get(f"{API}/consolidation/groups/GRP-NOPE").status_code == 404

    # costs: allocations add up to the shared trip cost
    c = client.get(f"{API}/costs/{g['id']}").json()
    assert c["sharedCost"] < c["individualCost"] and c["savings"] > 0
    assert sum(a["sharedCost"] for a in c["allocations"]) == pytest.approx(c["sharedCost"], abs=0.005)
    assert sum(p["sharedCost"] for p in c["perShipment"]) == pytest.approx(c["sharedCost"], abs=0.005)
    est = client.post(f"{API}/costs/estimate", json={"shipment_ids": sorted(ids)}).json()
    assert est["sharedCost"] == pytest.approx(c["sharedCost"], abs=0.01) and "disclaimer" in est
    assert client.post(f"{API}/costs/estimate", json={"shipment_ids": ["SHP-NOPE"]}).status_code == 404

    # truck matching
    m = client.get(f"{API}/trucks/matches", params={"group_id": g["id"]})
    assert m.status_code == 200 and m.json()[0]["truckId"] == truck["id"]
    assert client.get(f"{API}/trucks/matches", params={"shipment_ids": ",".join(sorted(ids))}).status_code == 200

    # assignment
    r = client.post(f"{API}/assignments", json={"truck_id": truck["id"], "group_id": g["id"]})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["success"] is True and body["truckId"] == truck["id"] and body["groupId"] == g["id"] and body["assignmentId"]
    assert client.get(f"{API}/trucks/{truck['id']}").json()["status"] == "Loading"
    assert client.get(f"{API}/trucks/{truck['id']}").json()["loadedWeightKg"] == 1200
    assert {s["shipmentStatus"] for s in client.get(f"{API}/shipments").json()} == {"Assigned"}
    assert client.get(f"{API}/assignments/{body['assignmentId']}").json()["truckId"] == truck["id"]
    assert len(client.get(f"{API}/assignments").json()) == 1

    # duplicate assignment is refused with a clear error
    dup = client.post(f"{API}/assignments", json={"truck_id": truck["id"], "group_id": g["id"]})
    assert dup.status_code == 409 and dup.json()["success"] is False and dup.json()["message"]
    assert len(client.get(f"{API}/assignments").json()) == 1
    assert client.get(f"{API}/assignments/ASG-NOPE").status_code == 404
    # matching a group that is already assigned is refused too
    assert client.get(f"{API}/trucks/matches", params={"group_id": g["id"]}).status_code == 409


def test_assignment_over_capacity_is_rejected(client):
    client.post(f"{API}/simulation/reset")
    truck = client.post(f"{API}/trucks", json={"truckType": "Mini Truck", "locationName": "Coimbatore"}).json()
    a = _post_ship(client, weightKg=1000, volumeM3=3)
    b = _post_ship(client, weightKg=1000, volumeM3=3)
    r = client.post(f"{API}/assignments", json={"truck_id": truck["id"], "shipment_ids": [a["id"], b["id"]]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "CAPACITY_EXCEEDED"
    assert client.get(f"{API}/trucks/{truck['id']}").json()["loadedWeightKg"] == 0
    assert client.get(f"{API}/assignments").json() == []


def test_blocked_group_cannot_be_matched_or_assigned(client):
    client.post(f"{API}/simulation/reset")
    truck = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Coimbatore"}).json()
    rice = _post_ship(client, category="Food", cargoName="Packed rice bags", packaging="25 kg bags")
    thinner = _post_ship(client, category="Hazardous", cargoName="Paint thinner", hazardous=True, unNumber="UN1263", hazardClass="3",
                         packaging="UN-rated drums", handlingRequirements=["keep upright"])
    pair = [rice["id"], thinner["id"]]
    m = client.get(f"{API}/trucks/matches", params={"shipment_ids": ",".join(pair)})
    assert m.status_code == 409 and m.json()["error"]["code"] == "SAFETY_BLOCKED"
    a = client.post(f"{API}/assignments", json={"truck_id": truck["id"], "shipment_ids": pair})
    assert a.status_code == 409 and a.json()["error"]["code"] == "SAFETY_BLOCKED"
    groups = client.post(f"{API}/consolidation/run").json()
    assert not [g for g in groups if g["status"] == "Recommended"]
    assert client.get(f"{API}/trucks/{truck['id']}").json()["status"] == "Available"


# --------------------------------------------------------------------------- return loads
def test_return_load_search_and_assignment(client):
    client.post(f"{API}/simulation/reset")
    truck = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Chennai", "destination": "Coimbatore",
                                               "returnDestination": "Coimbatore", "status": "Returning"}).json()
    avail = client.post(f"{API}/trucks", json={"truckType": "LCV", "locationName": "Chennai", "returnDestination": "Coimbatore"}).json()
    cargo = _post_ship(client, origin="Chennai", destination="Coimbatore", returnLoad=True)

    r = client.post(f"{API}/return-loads/search", json={})
    assert r.status_code == 200, r.text
    matches = r.json()
    assert [(m["truckId"], m["shipmentId"]) for m in matches] == [(truck["id"], cargo["id"])]
    m = matches[0]
    assert m["compatibilityStatus"] == "APPROVED_FOR_REVIEW" and m["additionalDistanceKm"] >= 0 and m["reasoning"]
    assert [x["shipmentId"] for x in client.get(f"{API}/return-loads").json()] == [cargo["id"]]

    # an Available truck is NOT assumed to be on a return trip
    na = client.post(f"{API}/return-loads/search", json={"truck_id": avail["id"]})
    assert na.status_code == 409 and na.json()["error"]["code"] == "TRUCK_NOT_RETURN_ELIGIBLE"

    ok = client.post(f"{API}/return-loads/assign", json={"truck_id": truck["id"], "shipment_id": cargo["id"]})
    assert ok.status_code == 201 and ok.json()["success"]
    assert client.post(f"{API}/return-loads/assign", json={"truck_id": truck["id"], "shipment_id": cargo["id"]}).status_code == 409


# --------------------------------------------------------------------------- dashboard & analytics
def test_dashboard_and_analytics_are_computed_from_stored_data(client):
    client.post(f"{API}/simulation/generate", json={"seed": 21, "replace": True})
    trucks = client.get(f"{API}/trucks").json()
    ships = client.get(f"{API}/shipments").json()
    groups = client.get(f"{API}/consolidation/groups").json()

    d = client.get(f"{API}/dashboard")
    assert d.status_code == 200
    dm = d.json()["metrics"]
    assert dm["availableTrucks"] == sum(1 for t in trucks if t["status"] == "Available")
    assert dm["activeTrucks"] + dm["availableTrucks"] == len(trucks)
    assert dm["totalShipments"] == len(ships)
    for key in ("availableLoads", "combinedTrips", "returnLoadsFound", "loadsRequiringSafetyReview", "estimatedSavings"):
        assert key in dm
    assert d.json()["recentShipments"] and d.json()["streaming"]["activeMode"] == "local-simulated"

    a = client.get(f"{API}/analytics").json()
    rec = [g for g in groups if g["status"] == "Recommended"]
    assert a["totalShipments"] == len(ships)
    assert a["consolidatedTrips"] == len(rec)
    assert a["estimatedSavings"] == pytest.approx(sum(g["potentialSavings"] for g in rec), abs=0.01)
    assert a["estimatedIndividualCosts"] >= a["consolidatedCosts"] >= 0
    for key in ("availableShipments", "consolidatedShipments", "assignedTrucks", "returnLoadsMatched", "capacityUtilizationPct",
                "emptyReturnOpportunities", "safetyHolds", "conditionalScreenings", "blockedLoads", "successfulMatches"):
        assert key in a

    costs = client.get(f"{API}/analytics/costs").json()
    assert costs["totalSavings"] == pytest.approx(a["estimatedSavings"], abs=0.01) and "disclaimer" in costs
    util = client.get(f"{API}/analytics/utilization").json()
    assert len(util["trucks"]) == len(trucks) and 0 <= util["averageUtilizationPct"] <= 100
    saf = client.get(f"{API}/analytics/safety").json()
    held = [s for s in ships if s["compatibilityStatus"] in ("REVIEW_REQUIRED", "BLOCKED")]
    assert saf["shipmentsByScreeningStatus"].get("REVIEW_REQUIRED", 0) + saf["shipmentsByScreeningStatus"].get("BLOCKED", 0) == len(held)
    assert saf["disclaimer"]


def test_dashboard_changes_with_the_data(client):
    client.post(f"{API}/simulation/reset")
    assert client.get(f"{API}/dashboard").json()["metrics"]["totalShipments"] == 0
    _post_ship(client)
    assert client.get(f"{API}/dashboard").json()["metrics"]["totalShipments"] == 1


def test_generated_data_produces_safety_screening_variety(client):
    client.post(f"{API}/simulation/generate", json={"seed": 42, "replace": True})
    statuses = {s["compatibilityStatus"] for s in client.get(f"{API}/shipments").json()}
    assert "APPROVED_FOR_REVIEW" in statuses and statuses & {"REVIEW_REQUIRED", "CONDITIONAL"}
