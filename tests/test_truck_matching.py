from datetime import timedelta

from app.core.config import get_settings
from app.services.truck_matching_engine import rank_trucks
from helpers import BASE, NOW, food, make_ship, make_truck, solvent


def _ships(db, n=3, **over):
    return [make_ship(db, business_name=f"Biz {i}", **over) for i in range(n)]


def _reasons(res):
    return {r["truckId"]: r["reason"] for r in res["rejected"]}


def test_matching_returns_required_fields(db):
    truck = make_truck(db)
    res = rank_trucks(db, _ships(db), now=NOW)
    assert not res["blocked"]
    m = res["matches"][0]
    assert m["truckId"] == truck.id
    for key in ("totalCapacityKg", "availableCapacityKg", "availableVolumeM3", "detourKm", "estimatedArrival", "routeSuitability",
                "matchingScore", "estimatedCost", "matchReasoning"):
        assert key in m
    assert m["matchReasoning"]


def test_weight_capacity_is_a_hard_constraint(db):
    small = make_truck(db, truck_type="Mini Truck")      # 1,500 kg
    big = make_truck(db, truck_type="LCV")               # 3,500 kg
    res = rank_trucks(db, _ships(db, n=3, weight_kg=700, volume_m3=3), now=NOW)  # 2,100 kg
    assert [m["truckId"] for m in res["matches"]] == [big.id]
    assert "weight" in _reasons(res)[small.id]


def test_volume_capacity_is_a_hard_constraint(db):
    small = make_truck(db, truck_type="Mini Truck")      # 9 m3
    big = make_truck(db, truck_type="Medium Truck")      # 35 m3
    res = rank_trucks(db, _ships(db, n=2, weight_kg=300, volume_m3=7), now=NOW)  # 14 m3
    assert [m["truckId"] for m in res["matches"]] == [big.id]
    assert "volume" in _reasons(res)[small.id]


def test_partially_loaded_truck_uses_remaining_capacity(db):
    truck = make_truck(db, truck_type="Mini Truck", status="In Transit", loaded_weight_kg=1400, loaded_volume_m3=2,
                       destination="Chennai", route_cities=["Coimbatore", "Chennai"])
    res = rank_trucks(db, _ships(db, n=1), now=NOW)  # 400 kg > 100 kg remaining
    assert res["matches"] == []
    assert "weight" in _reasons(res)[truck.id]


def test_truck_status_must_allow_new_loads(db):
    loading = make_truck(db, status="Loading")
    unloading = make_truck(db, status="Unloading")
    res = rank_trucks(db, _ships(db), now=NOW)
    assert res["matches"] == []
    assert "status" in _reasons(res)[loading.id] and "status" in _reasons(res)[unloading.id]


def test_truck_too_far_from_pickup_is_rejected(db):
    far = make_truck(db, location_name="Chennai", origin_city="Chennai", home_city="Chennai",
                     lat=13.0827, lng=80.2707)  # ~500 km from the Coimbatore pickup
    res = rank_trucks(db, _ships(db), now=NOW)
    assert res["matches"] == []
    assert "pickup" in _reasons(res)[far.id]


def test_delivery_deadline_is_a_hard_constraint(db):
    make_truck(db)
    tight = [make_ship(db, delivery_deadline=BASE + timedelta(hours=1))]
    res = rank_trucks(db, tight, now=NOW)
    assert res["matches"] == []
    assert any("deadline" in r["reason"] or "window" in r["reason"] for r in res["rejected"])


def test_cold_chain_cargo_needs_a_reefer(db):
    plain = make_truck(db, truck_type="LCV")
    reefer = make_truck(db, truck_type="Reefer Truck")
    dairy = [make_ship(db, category="Refrigerated", cargo_name="Dairy products", temperature_req="2-8 C",
                       handling=["temperature controlled"], packaging="Insulated crates")]
    res = rank_trucks(db, dairy, now=NOW)
    assert [m["truckId"] for m in res["matches"]] == [reefer.id]
    assert "reefer" in _reasons(res)[plain.id]


def test_closer_truck_ranks_higher_and_scores_use_configured_weights(db):
    near = make_truck(db)                                             # at the pickup city
    farther = make_truck(db, location_name="Tiruppur", origin_city="Tiruppur", lat=11.1085, lng=77.3411)  # ~55 km away
    res = rank_trucks(db, _ships(db), now=NOW)
    ids = [m["truckId"] for m in res["matches"]]
    assert ids == [near.id, farther.id]
    scores = [m["matchingScore"] for m in res["matches"]]
    assert scores == sorted(scores, reverse=True)
    cfg = get_settings()
    assert abs(cfg.w_route + cfg.w_capacity + cfg.w_time + cfg.w_detour - 1.0) < 1e-9
    top = res["matches"][0]
    assert abs(sum(top["scoreBreakdown"].values()) - top["matchingScore"]) < 0.5


def test_blocked_safety_result_cannot_be_overridden_by_a_perfect_match(db):
    make_truck(db)  # perfectly positioned, ample capacity
    res = rank_trucks(db, [food(db), solvent(db)], now=NOW)
    assert res["blocked"] is True
    assert res["matches"] == []
    assert res["screening"].status.value == "BLOCKED"


def test_unresolved_cargo_cannot_be_matched(db):
    make_truck(db)
    unknown = make_ship(db, category="Miscellaneous", packaging=None, handling=[])
    res = rank_trucks(db, [unknown], now=NOW)
    assert res["blocked"] is True and res["matches"] == []
    assert res["screening"].status.value == "REVIEW_REQUIRED"
