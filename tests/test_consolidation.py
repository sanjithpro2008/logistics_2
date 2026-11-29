from datetime import timedelta

from app.models.entities import ConsolidationGroup, Shipment
from app.services.consolidation_engine import run_consolidation
from helpers import BASE, NOW, food, make_ship, make_truck, solvent


def _run(db, **kw):
    return run_consolidation(db, now=NOW, **kw)


def _recommended(groups):
    return [g for g in groups if g.status == "Recommended"]


def test_compatible_shipments_are_consolidated_with_explanation(db):
    ships = [make_ship(db, business_name=f"Biz {i}") for i in range(3)]
    groups = _recommended(_run(db))
    assert len(groups) == 1
    g = groups[0]
    assert set(g.shipment_ids) == {s.id for s in ships}
    assert g.screening_status == "APPROVED_FOR_REVIEW"
    assert g.total_weight_kg == 1200
    assert g.shared_cost < g.individual_cost
    assert g.savings > 0 and g.savings_pct > 0
    assert g.reasoning and any("fits one" in r for r in g.reasoning)
    assert g.distance_km > 0
    assert all(db.get(Shipment, s.id).status == "Consolidated" for s in ships)


def test_group_gets_a_suggested_truck_when_one_fits(db):
    truck = make_truck(db)  # LCV available in Coimbatore
    for i in range(3):
        make_ship(db, business_name=f"Biz {i}")
    g = _recommended(_run(db))[0]
    assert g.suggested_truck_id == truck.id


def test_weight_capacity_is_never_exceeded(db):
    make_ship(db, weight_kg=10000, volume_m3=20)
    make_ship(db, weight_kg=10000, volume_m3=20)  # 20,000 kg > largest vehicle (16,000 kg)
    assert _recommended(_run(db)) == []


def test_volume_capacity_is_never_exceeded(db):
    make_ship(db, weight_kg=700, volume_m3=30)
    make_ship(db, weight_kg=700, volume_m3=30)  # 60 m3 > largest vehicle (55 m3)
    assert _recommended(_run(db)) == []


def test_delivery_deadline_must_be_feasible(db):
    make_ship(db)
    make_ship(db, delivery_deadline=BASE + timedelta(hours=1))  # impossible: ~10 h of driving
    assert _recommended(_run(db)) == []


def test_pickup_windows_must_be_compatible(db):
    make_ship(db)
    make_ship(db, pickup_start=BASE + timedelta(days=5), pickup_end=BASE + timedelta(days=5, hours=6),
              delivery_deadline=BASE + timedelta(days=7))
    # second pickup is days later: grouping would force the first load to wait or miss its deadline
    assert _recommended(_run(db)) == []


def test_max_group_size_is_configurable(db):
    for i in range(5):
        make_ship(db, weight_kg=300, volume_m3=2, business_name=f"Biz {i}")
    groups = _recommended(_run(db, max_group_size=2))
    assert groups
    assert all(len(g.shipment_ids) <= 2 for g in groups)


def test_unresolved_cargo_is_never_in_a_recommended_group(db):
    ok1, ok2 = make_ship(db), make_ship(db)
    unknown = make_ship(db, category="Miscellaneous", packaging=None, handling=[])
    assert unknown.status == "Pending"
    groups = _recommended(_run(db))
    assert groups
    assert all(unknown.id not in g.shipment_ids for g in groups)
    assert {ok1.id, ok2.id} <= set(groups[0].shipment_ids)


def test_blocked_combination_is_never_recommended(db):
    f, h = food(db), solvent(db)
    groups = _run(db)
    assert not any({f.id, h.id} <= set(g.shipment_ids) for g in _recommended(groups))
    blocked = [g for g in groups if g.status == "Blocked"]
    assert blocked and blocked[0].screening_status == "BLOCKED"
    assert db.get(Shipment, f.id).status == "Available"  # still free to ship separately


def test_rerun_replaces_open_recommendations(db):
    for i in range(3):
        make_ship(db, business_name=f"Biz {i}")
    _run(db)
    first = db.query(ConsolidationGroup).count()
    _run(db)
    assert db.query(ConsolidationGroup).count() == first


def test_reefer_cargo_gets_a_reefer_vehicle(db):
    for i in range(2):
        make_ship(db, category="Refrigerated", cargo_name="Dairy products", temperature_req="2-8 C", handling=["temperature controlled"],
                  packaging="Insulated crates", business_name=f"Dairy {i}")
    g = _recommended(_run(db))[0]
    assert g.vehicle_type == "Reefer Truck"
