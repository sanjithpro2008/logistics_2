import pytest

from app.core.constants import VEHICLE_TYPES
from app.services.cost_engine import allocate_cost, estimate, group_cost, trip_cost, vehicle_for
from helpers import make_ship


@pytest.mark.parametrize("total", [1000.0, 1000.01, 3333.33, 7.0, 12345.67])
@pytest.mark.parametrize("weights,volumes", [
    ([100, 100, 100], [1, 1, 1]),
    ([300, 100], [1, 5]),
    ([1, 2, 3, 4, 5, 6, 7], [3, 3, 1, 9, 2, 2, 8]),
    ([777.7, 123.4, 55.5], [4.4, 0.7, 9.9]),
])
@pytest.mark.parametrize("wf", [0.0, 0.3, 0.7, 1.0])
def test_allocations_always_sum_exactly_to_the_trip_cost(total, weights, volumes, wf):
    paise = allocate_cost(total, weights, volumes, wf)
    assert sum(paise) == round(total * 100)
    assert all(p >= 0 for p in paise)


def test_weight_is_the_primary_allocation_factor():
    heavy, light = allocate_cost(1000, [300, 100], [1, 1], 1.0)
    assert (heavy, light) == (75000, 25000)
    # volume influences the split when the weight factor is below 1
    heavy2, light2 = allocate_cost(1000, [300, 100], [1, 9], 0.7)
    assert heavy2 > light2 and heavy2 < heavy


def test_trip_cost_uses_base_distance_detour_and_handling():
    spec = VEHICLE_TYPES["LCV"]
    c = trip_cost("LCV", 100, detour_km=10, n_shipments=2, handling_per_shipment=50)
    assert c["total"] == pytest.approx(spec["base_cost"] + spec["cost_per_km"] * 110 + 100)
    assert c["detourCost"] == pytest.approx(spec["cost_per_km"] * 10)


def test_vehicle_selection_respects_weight_volume_and_reefer():
    assert vehicle_for(1000, 5) == "Mini Truck"
    assert vehicle_for(2000, 5) == "LCV"
    assert vehicle_for(1000, 12) == "LCV"          # volume forces the bigger vehicle
    assert vehicle_for(500, 2, reefer=True) == "Reefer Truck"
    assert vehicle_for(20000, 10) is None


def test_group_cost_breakdown_adds_up_and_shows_savings(db):
    ships = [make_ship(db, business_name="Kongu Textiles", weight_kg=900, volume_m3=6),
             make_ship(db, business_name="Annapoorna Foods", weight_kg=300, volume_m3=2),
             make_ship(db, business_name="Kongu Textiles", weight_kg=200, volume_m3=1.5)]
    c = estimate(ships)
    assert c["sharedTotal"] < c["individualTotal"]
    assert c["savings"] == pytest.approx(c["individualTotal"] - c["sharedTotal"], abs=0.01)
    assert c["savingsPct"] == pytest.approx(100 * c["savings"] / c["individualTotal"], abs=0.1)
    assert sum(p["sharedCost"] for p in c["perShipment"]) == pytest.approx(c["sharedTotal"], abs=0.005)
    assert sum(a["sharedCost"] for a in c["allocations"]) == pytest.approx(c["sharedTotal"], abs=0.005)
    assert sum(a["individualCost"] for a in c["allocations"]) == pytest.approx(c["individualTotal"], abs=0.01)
    # businesses are aggregated (two Kongu shipments -> one allocation row) and the heaviest business pays the most
    by = {a["businessName"]: a for a in c["allocations"]}
    assert set(by) == {"Kongu Textiles", "Annapoorna Foods"}
    assert by["Kongu Textiles"]["shipmentIds"] == [ships[0].id, ships[2].id]
    assert by["Kongu Textiles"]["sharedCost"] > by["Annapoorna Foods"]["sharedCost"]
    assert c["disclaimer"] and "not real market quotations" in c["disclaimer"].lower()


def test_each_participant_pays_no_more_than_going_alone(db):
    ships = [make_ship(db, weight_kg=400, volume_m3=2.5, business_name=f"Biz {i}") for i in range(4)]
    c = group_cost(ships, route_km=500)
    assert all(p["sharedCost"] <= p["individualCost"] for p in c["perShipment"])


def test_individual_shipment_cost_is_estimated_from_its_own_lane(db):
    s = make_ship(db)
    c = group_cost([s], route_km=500)
    assert c["individualTotal"] > 0
    assert c["savings"] == pytest.approx(c["individualTotal"] - c["sharedTotal"], abs=0.01)
