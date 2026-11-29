import pytest

from app.core.errors import APIError
from app.models.entities import Assignment, ConsolidationGroup, Shipment, Truck
from app.services.assignment_service import assign_truck
from app.services.consolidation_engine import run_consolidation
from helpers import NOW, food, make_ship, make_truck, solvent


def _ids(ships):
    return [s.id for s in ships]


def test_assign_truck_to_ad_hoc_shipments_updates_everything(db):
    truck = make_truck(db)
    ships = [make_ship(db, business_name=f"Biz {i}") for i in range(2)]
    a, match = assign_truck(db, truck.id, shipment_ids=_ids(ships), now=NOW)

    assert a.kind == "forward" and a.status == "Confirmed" and a.truck_id == truck.id
    assert a.screening_status == "APPROVED_FOR_REVIEW"
    assert match["matchingScore"] > 0
    db.expire_all()
    t = db.get(Truck, truck.id)
    assert t.status == "Loading"
    assert t.loaded_weight_kg == 800 and t.loaded_volume_m3 == pytest.approx(5.0)
    assert t.destination == "Chennai"
    for s in ships:
        row = db.get(Shipment, s.id)
        assert row.status == "Assigned" and row.truck_id == truck.id
    assert db.query(Assignment).count() == 1
    assert db.get(ConsolidationGroup, a.group_id).status == "Assigned"


def test_assign_a_recommended_group(db):
    truck = make_truck(db)
    for i in range(3):
        make_ship(db, business_name=f"Biz {i}")
    group = [g for g in run_consolidation(db, now=NOW) if g.status == "Recommended"][0]
    a, _ = assign_truck(db, truck.id, group_id=group.id, now=NOW)
    db.expire_all()
    assert db.get(ConsolidationGroup, group.id).status == "Assigned"
    assert a.group_id == group.id
    assert {db.get(Shipment, i).status for i in group.shipment_ids} == {"Assigned"}


def test_shipments_cannot_be_assigned_twice(db):
    t1, t2 = make_truck(db), make_truck(db)
    ships = [make_ship(db), make_ship(db)]
    assign_truck(db, t1.id, shipment_ids=_ids(ships), now=NOW)
    with pytest.raises(APIError) as e:
        assign_truck(db, t2.id, shipment_ids=_ids(ships), now=NOW)
    assert e.value.status_code == 409 and e.value.code == "SHIPMENT_ALREADY_ASSIGNED"
    assert db.query(Assignment).count() == 1


def test_an_assigned_group_cannot_be_assigned_again(db):
    t1, t2 = make_truck(db), make_truck(db)
    for i in range(3):
        make_ship(db, business_name=f"Biz {i}")
    group = [g for g in run_consolidation(db, now=NOW) if g.status == "Recommended"][0]
    assign_truck(db, t1.id, group_id=group.id, now=NOW)
    with pytest.raises(APIError) as e:
        assign_truck(db, t2.id, group_id=group.id, now=NOW)
    assert e.value.status_code == 409 and e.value.code == "GROUP_ALREADY_ASSIGNED"


def test_truck_cannot_be_loaded_beyond_weight_capacity(db):
    truck = make_truck(db, truck_type="Mini Truck")  # 1,500 kg
    ships = [make_ship(db, weight_kg=1000, volume_m3=3), make_ship(db, weight_kg=1000, volume_m3=3)]
    with pytest.raises(APIError) as e:
        assign_truck(db, truck.id, shipment_ids=_ids(ships), now=NOW)
    assert e.value.status_code == 422 and e.value.code == "CAPACITY_EXCEEDED"
    db.expire_all()
    assert db.get(Truck, truck.id).loaded_weight_kg == 0
    assert all(db.get(Shipment, s.id).status == "Available" for s in ships)  # nothing changed


def test_truck_cannot_be_loaded_beyond_volume_capacity(db):
    truck = make_truck(db, truck_type="Mini Truck")  # 9 m3
    ships = [make_ship(db, weight_kg=200, volume_m3=6), make_ship(db, weight_kg=200, volume_m3=6)]
    with pytest.raises(APIError) as e:
        assign_truck(db, truck.id, shipment_ids=_ids(ships), now=NOW)
    assert e.value.code == "CAPACITY_EXCEEDED"


def test_a_second_assignment_respects_what_is_already_on_the_truck(db):
    truck = make_truck(db, truck_type="Mini Truck")  # 1,500 kg
    first = [make_ship(db, weight_kg=1000, volume_m3=3)]
    second = [make_ship(db, weight_kg=600, volume_m3=2)]
    assign_truck(db, truck.id, shipment_ids=_ids(first), now=NOW)
    db.refresh(truck)
    # the truck is now 'Loading' and no longer takes new loads at all
    with pytest.raises(APIError) as e:
        assign_truck(db, truck.id, shipment_ids=_ids(second), now=NOW)
    assert e.value.code == "TRUCK_NOT_AVAILABLE"


def test_unavailable_truck_is_rejected(db):
    truck = make_truck(db, status="Unloading")
    with pytest.raises(APIError) as e:
        assign_truck(db, truck.id, shipment_ids=_ids([make_ship(db)]), now=NOW)
    assert e.value.status_code == 409 and e.value.code == "TRUCK_NOT_AVAILABLE"


def test_blocked_cargo_cannot_be_assigned_even_to_a_perfect_truck(db):
    truck = make_truck(db)
    ships = [food(db), solvent(db)]
    with pytest.raises(APIError) as e:
        assign_truck(db, truck.id, shipment_ids=_ids(ships), now=NOW)
    assert e.value.status_code == 409 and e.value.code == "SAFETY_BLOCKED"
    db.expire_all()
    assert db.query(Assignment).count() == 0
    assert db.get(Truck, truck.id).status == "Available"


def test_unresolved_cargo_cannot_be_assigned_without_review(db):
    truck = make_truck(db)
    unknown = make_ship(db, category="Miscellaneous", packaging=None, handling=[])
    with pytest.raises(APIError) as e:
        assign_truck(db, truck.id, shipment_ids=[unknown.id], now=NOW)
    assert e.value.status_code == 409
    assert e.value.code in ("SHIPMENT_NOT_AVAILABLE", "SAFETY_REVIEW_REQUIRED")


def test_safety_is_rescreened_at_assignment_time(db):
    """A group that was 'Recommended' must not be assignable if the stored cargo data later fails screening."""
    truck = make_truck(db)
    ships = [make_ship(db, business_name=f"Biz {i}") for i in range(3)]
    group = [g for g in run_consolidation(db, now=NOW) if g.status == "Recommended"][0]
    victim = db.get(Shipment, ships[0].id)
    victim.category, victim.cargo_name = "Food", "Packed rice bags"        # cargo edited after the recommendation
    db.add(Shipment(id="SHP-9999", business_name="Chem Co", cargo_name="Industrial solvent blend", category="Hazardous", subcategory="Chemicals",
                    weight_kg=100, volume_m3=1, origin="Coimbatore", destination="Chennai", pickup_start=victim.pickup_start,
                    pickup_end=victim.pickup_end, delivery_deadline=victim.delivery_deadline, handling=[], hazardous=True,
                    status="Consolidated", group_id=group.id, compatibility_status="REVIEW_REQUIRED"))
    group.shipment_ids = list(group.shipment_ids) + ["SHP-9999"]
    db.commit()
    with pytest.raises(APIError) as e:
        assign_truck(db, truck.id, group_id=group.id, now=NOW)
    assert e.value.status_code == 409 and e.value.code.startswith("SAFETY_")


def test_unknown_truck_and_shipment_return_404(db):
    ship = make_ship(db)
    with pytest.raises(APIError) as e:
        assign_truck(db, "TRK-404", shipment_ids=[ship.id], now=NOW)
    assert e.value.status_code == 404
    with pytest.raises(APIError) as e:
        assign_truck(db, "TRK-001", shipment_ids=["SHP-404"], now=NOW)
    assert e.value.status_code == 404
