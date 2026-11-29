import pytest

from app.core.constants import ScreeningStatus as S
from app.services.safety_engine import screen
from helpers import food, make_ship, oxidiser, solvent


def test_ordinary_cargo_is_only_approved_for_review(db):
    sc = screen([make_ship(db)])
    assert sc.status == S.APPROVED_FOR_REVIEW
    assert sc.passes
    assert sc.warnings and "NOT dangerous-goods certification" in sc.warnings[0]
    assert sc.required_actions  # an operator must still verify the manifest


def test_unknown_cargo_is_never_auto_approved(db):
    s = make_ship(db, category="Miscellaneous", cargo_name="Unlabelled sealed boxes", packaging=None, handling=[])
    sc = screen([s])
    assert sc.status == S.REVIEW_REQUIRED
    assert not sc.passes
    # creation flow: held as Pending, never Available
    assert s.status == "Pending"
    assert s.compatibility_status == "REVIEW_REQUIRED"


def test_unclassified_hazardous_cargo_requires_review(db):
    s = make_ship(db, category="Hazardous", cargo_name="Lab reagent mix (unclassified)", hazardous=True, packaging=None, handling=[])
    assert screen([s]).status == S.REVIEW_REQUIRED
    assert s.status == "Pending"


def test_verified_hazardous_cargo_is_conditional_not_approved(db):
    sc = screen([solvent(db)])
    assert sc.status == S.CONDITIONAL
    assert sc.passes
    assert any("dangerous-goods" in a.lower() or "segregation" in a.lower() for a in sc.required_actions)


def test_hazardous_without_packaging_info_requires_review(db):
    s = solvent(db, packaging=None)
    assert screen([s]).status == S.REVIEW_REQUIRED


def test_food_with_chemicals_is_blocked(db):
    sc = screen([food(db), solvent(db)])
    assert sc.status == S.BLOCKED
    assert not sc.passes
    assert any("food" in r.lower() for r in sc.reasons)


def test_food_with_unverified_chemical_cargo_is_blocked(db):
    chem = make_ship(db, category="General", cargo_name="Industrial solvent blend", subcategory="Chemicals", packaging="Drums")
    sc = screen([food(db), chem])
    assert sc.status == S.BLOCKED


def test_flammable_with_oxidiser_is_blocked(db):
    sc = screen([solvent(db), oxidiser(db)])
    assert sc.status == S.BLOCKED
    assert any("flammable" in r.lower() and "oxidiser" in r.lower() for r in sc.reasons)


def test_hazardous_pair_with_missing_classification_is_not_cleared(db):
    a = solvent(db)
    b = make_ship(db, category="Hazardous", cargo_name="Mystery drum", hazardous=True, packaging="Drum")
    sc = screen([a, b])
    assert sc.status in (S.REVIEW_REQUIRED, S.BLOCKED)
    assert not sc.passes


def test_incompatible_temperature_requirements_are_blocked(db):
    dairy = make_ship(db, category="Refrigerated", cargo_name="Dairy products", temperature_req="2-8 C",
                      handling=["temperature controlled"], packaging="Insulated crates")
    seafood = make_ship(db, category="Refrigerated", cargo_name="Frozen seafood", temperature_req="frozen -18 C",
                        handling=["temperature controlled"], packaging="Insulated boxes")
    assert screen([dairy]).status == S.APPROVED_FOR_REVIEW
    sc = screen([dairy, seafood])
    assert sc.status == S.BLOCKED
    assert any("temperature" in r.lower() for r in sc.reasons)


def test_fragile_cargo_without_packaging_is_conditional(db):
    s = make_ship(db, category="Fragile", cargo_name="Glassware cartons", handling=["fragile"], packaging=None)
    sc = screen([s])
    assert sc.status == S.CONDITIONAL
    assert sc.passes  # conditional can proceed to review, but only with the listed actions
    assert sc.required_actions


def test_conflicting_odour_handling_is_blocked(db):
    spice = make_ship(db, category="Food", cargo_name="Dried chilli and spices", handling=["strong odor", "keep dry"], packaging="Jute sacks")
    tea = make_ship(db, category="Food", cargo_name="Tea packets", handling=["odor sensitive", "keep dry"], packaging="Sealed cartons")
    assert screen([spice, tea]).status == S.BLOCKED


def test_unrecognised_handling_requirement_requires_review(db):
    s = make_ship(db, handling=["levitate gently"])
    assert screen([s]).status == S.REVIEW_REQUIRED


def test_group_status_is_the_most_restrictive_finding(db):
    ok = make_ship(db)
    unknown = make_ship(db, category="Miscellaneous", packaging=None, handling=[])
    assert screen([ok, unknown]).status == S.REVIEW_REQUIRED
    assert screen([ok, food(db), solvent(db)]).status == S.BLOCKED


def test_screening_an_empty_group_is_rejected():
    with pytest.raises(ValueError):
        screen([])


def test_result_contains_reasons_warnings_and_actions(db):
    sc = screen([food(db), solvent(db)]).to_dict()
    for key in ("status", "reasons", "warnings", "requiredActions", "suggestedAction"):
        assert key in sc
    assert sc["reasons"] and sc["warnings"] and sc["requiredActions"]
