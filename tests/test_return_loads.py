import pytest

from app.core.errors import APIError
from app.services.assignment_service import assign_return_load
from app.services.return_matching_engine import find_return_loads
from helpers import NOW, make_truck, return_ship, returning_truck


def test_returning_truck_gets_a_return_load_on_its_corridor(db):
    truck = returning_truck(db)
    cargo = return_ship(db)
    res = find_return_loads(db, now=NOW)
    assert len(res) == 1
    m = res[0]
    assert m["truckId"] == truck.id and m["shipmentId"] == cargo.id
    assert m["additionalDistanceKm"] <= 1.0  # cargo lies exactly on the Chennai -> Coimbatore leg
    assert m["compatibilityStatus"] == "APPROVED_FOR_REVIEW"
    assert m["reasoning"] and m["estimatedAdditionalCost"] > 0 and m["matchingScore"] > 0


def test_cargo_off_the_return_corridor_is_not_matched(db):
    returning_truck(db)
    return_ship(db, origin="Madurai", destination="Kochi")  # ~170 km off the Chennai -> Coimbatore corridor
    assert find_return_loads(db, now=NOW) == []


def test_wrong_direction_cargo_is_not_matched(db):
    returning_truck(db)
    return_ship(db, origin="Coimbatore", destination="Chennai")  # heads the wrong way
    assert find_return_loads(db, now=NOW) == []


@pytest.mark.parametrize("status", ["Available", "Loading"])
def test_truck_is_not_assumed_to_return_just_because_a_destination_is_known(db, status):
    truck = returning_truck(db, status=status)
    return_ship(db)
    assert find_return_loads(db, now=NOW) == []
    with pytest.raises(APIError) as e:
        find_return_loads(db, truck_id=truck.id, now=NOW)
    assert e.value.status_code == 409 and e.value.code == "TRUCK_NOT_RETURN_ELIGIBLE"


def test_in_transit_truck_return_leg_starts_at_its_forward_destination(db):
    make_truck(db, status="In Transit", location_name="Near Salem", lat=11.66, lng=78.14, origin_city="Coimbatore", destination="Chennai",
               return_destination="Coimbatore", route_cities=["Coimbatore", "Salem", "Chennai"], eta=NOW)
    cargo = return_ship(db)
    assert [m["shipmentId"] for m in find_return_loads(db, now=NOW)] == [cargo.id]


def test_return_capacity_accounts_for_load_already_booked(db):
    returning_truck(db, truck_type="Mini Truck", return_weight_kg=1400, return_volume_m3=2)  # 100 kg free
    return_ship(db, weight_kg=500)
    assert find_return_loads(db, now=NOW) == []


def test_oversized_return_cargo_cannot_be_assigned(db):
    truck = returning_truck(db, truck_type="Mini Truck")
    big = return_ship(db, weight_kg=2000, volume_m3=5)
    assert find_return_loads(db, now=NOW) == []
    with pytest.raises(APIError) as e:
        assign_return_load(db, truck.id, big.id, now=NOW)
    assert e.value.code == "CAPACITY_EXCEEDED"


def test_return_cargo_uses_the_same_safety_screening(db):
    truck = returning_truck(db)
    rice = return_ship(db, category="Food", cargo_name="Packed rice bags", packaging="25 kg PP bags", handling=["keep dry"])
    thinner = return_ship(db, category="Hazardous", cargo_name="Paint thinner (flammable liquid)", hazardous=True, un_number="UN1263",
                          hazard_class="3", packaging="UN-rated drums", handling=["keep upright"])
    # each is acceptable alone ...
    assert {m["shipmentId"] for m in find_return_loads(db, now=NOW)} == {rice.id, thinner.id}
    # ... but once food is booked on the return leg, the chemical cargo must be refused
    assign_return_load(db, truck.id, rice.id, now=NOW)
    assert thinner.id not in {m["shipmentId"] for m in find_return_loads(db, now=NOW)}
    with pytest.raises(APIError) as e:
        assign_return_load(db, truck.id, thinner.id, now=NOW)
    assert e.value.status_code == 409 and e.value.code == "SAFETY_BLOCKED"


def test_unresolved_cargo_is_not_offered_as_a_return_load(db):
    returning_truck(db)
    unknown = return_ship(db, category="Miscellaneous", packaging=None, handling=[])
    assert unknown.status == "Pending"
    assert find_return_loads(db, now=NOW) == []


def test_return_assignment_updates_truck_and_prevents_double_booking(db):
    truck = returning_truck(db)
    cargo = return_ship(db)
    a, _ = assign_return_load(db, truck.id, cargo.id, now=NOW)
    assert a.kind == "return" and a.status == "Confirmed"
    db.refresh(truck)
    db.refresh(cargo)
    assert cargo.status == "Assigned" and cargo.truck_id == truck.id
    assert truck.return_weight_kg == cargo.weight_kg
    with pytest.raises(APIError) as e:
        assign_return_load(db, truck.id, cargo.id, now=NOW)
    assert e.value.code == "SHIPMENT_ALREADY_ASSIGNED"


def test_already_assigned_cargo_is_not_searched_again(db):
    truck = returning_truck(db)
    cargo = return_ship(db)
    assign_return_load(db, truck.id, cargo.id, now=NOW)
    assert find_return_loads(db, now=NOW) == []
