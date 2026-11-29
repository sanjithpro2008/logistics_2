"""Cargo compatibility SCREENING engine (preliminary prototype rules).

This is NOT dangerous-goods certification. It is deliberately conservative: anything unknown,
unclassified or inconsistent is held for review, and APPROVED_FOR_REVIEW only means "no
incompatibility found by the configured prototype checks - an operator must still review".

The final status of a group is the MOST RESTRICTIVE status found (BLOCKED > REVIEW_REQUIRED >
CONDITIONAL > APPROVED_FOR_REVIEW). No score elsewhere in the system can override it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Iterable

from app.core.constants import SAFETY_LABELS, SAFETY_SEVERITY
from app.core.constants import ScreeningStatus as S
from app.models.cargo_rules import (
    BLOCKED_CLASS_PAIRS, CANONICAL_CATEGORY, FOOD_SENSITIVE, OUT_OF_SCOPE_CLASSES, PACKAGING_EXPECTED,
    VALID_HAZARD_CLASSES, looks_like_chemical, normalize_handling,
)
from app.utils.helpers import distinct, is_ambient_text, normalize_hazard_class, normalize_un, parse_temperature

DISCLAIMER = "Preliminary prototype screening using simplified rules. This is NOT dangerous-goods certification or a regulatory approval."
SUGGESTED = {
    S.BLOCKED: "Do not combine these shipments. Ship separately or remove the conflicting cargo.",
    S.REVIEW_REQUIRED: "Hold: complete classification / a safety review before consolidation or assignment.",
    S.CONDITIONAL: "Proceed only after the listed conditions are confirmed by the operator.",
    S.APPROVED_FOR_REVIEW: "Eligible for operator review; confirm the manifest before dispatch.",
}


@dataclass
class Screening:
    status: S = S.APPROVED_FOR_REVIEW
    reasons: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    required_actions: list = field(default_factory=list)
    handling_concerns: list = field(default_factory=list)
    categories: list = field(default_factory=list)
    shipment_ids: list = field(default_factory=list)
    matrix: list = field(default_factory=list)

    @property
    def label(self) -> str:
        return SAFETY_LABELS[self.status.value]

    @property
    def passes(self) -> bool:
        """True when the group may be recommended (still subject to operator review)."""
        return self.status in (S.APPROVED_FOR_REVIEW, S.CONDITIONAL)

    def to_dict(self) -> dict:
        return {
            "status": self.status.value, "label": self.label, "reasons": self.reasons, "warnings": self.warnings,
            "requiredActions": self.required_actions, "handlingConcerns": self.handling_concerns,
            "categories": self.categories, "shipmentIds": self.shipment_ids, "matrix": self.matrix,
            "suggestedAction": SUGGESTED[self.status],
        }


class _Acc:
    def __init__(self):
        self.status = S.APPROVED_FOR_REVIEW
        self.reasons: list = []
        self.actions: list = []

    def flag(self, status: S, reason: str, action: str = None) -> None:
        if SAFETY_SEVERITY[status] > SAFETY_SEVERITY[self.status]:
            self.status = status
        self.reasons.append(f"[{status.value}] {reason}")
        if action:
            self.actions.append(action)


def _info(s) -> dict:
    cat = CANONICAL_CATEGORY.get((s.category or "").strip().lower())
    known, unknown = normalize_handling(s.handling)
    haz = bool(s.hazardous) or cat == "Hazardous"
    return {
        "s": s, "id": s.id, "cat": cat, "raw_cat": s.category, "haz": haz,
        "hclass": normalize_hazard_class(s.hazard_class), "un": normalize_un(s.un_number),
        "temp": parse_temperature(s.temperature_req), "ambient": is_ambient_text(s.temperature_req),
        "known": known, "unknown": unknown, "packaging": bool((s.packaging or "").strip()),
        "chem": haz or looks_like_chemical(s.cargo_name, getattr(s, "subcategory", None)),
    }


def _check_one(i: dict, acc: _Acc) -> None:
    sid, cat = i["id"], i["cat"]
    if cat is None:
        acc.flag(S.REVIEW_REQUIRED, f"{sid}: cargo category '{i['raw_cat']}' is unknown/unclassified (unknown cargo is never auto-approved).",
                 f"Classify {sid} (category, handling, hazard status) and re-screen.")
    if i["haz"]:
        if cat not in (None, "Hazardous"):
            acc.flag(S.REVIEW_REQUIRED, f"{sid}: flagged hazardous but category is '{cat}' (inconsistent classification).", f"Correct the category/hazard flag of {sid}.")
        if cat == "Hazardous" and not i["s"].hazardous:
            acc.flag(S.REVIEW_REQUIRED, f"{sid}: category is Hazardous but the hazardous flag is not set (inconsistent).", f"Correct the hazard flag of {sid}.")
        hc = i["hclass"]
        if hc is None or hc not in VALID_HAZARD_CLASSES:
            acc.flag(S.REVIEW_REQUIRED, f"{sid}: unclassified hazardous cargo (hazard class missing or not recognised).", f"Provide the hazard class and UN number for {sid}.")
        elif hc in OUT_OF_SCOPE_CLASSES:
            acc.flag(S.BLOCKED, f"{sid}: hazard class {hc} (explosives/radioactive) is outside what this prototype can screen.", "Refer to a licensed dangerous-goods specialist; do not load.")
        else:
            if not i["un"]:
                acc.flag(S.REVIEW_REQUIRED, f"{sid}: UN number is missing or invalid.", f"Provide a valid 4-digit UN number for {sid}.")
            if not i["packaging"]:
                acc.flag(S.REVIEW_REQUIRED, f"{sid}: hazardous cargo with no packaging information.", f"Provide UN-rated packaging details for {sid}.")
            if i["un"] and i["packaging"]:
                acc.flag(S.CONDITIONAL, f"{sid}: verified hazardous cargo (class {hc}, UN{i['un']}) needs dangerous-goods carrier checks.",
                         "Confirm a DG-qualified carrier/vehicle, placarding, documentation and segregation with a licensed specialist.")
    elif i["hclass"] or i["un"]:
        acc.flag(S.REVIEW_REQUIRED, f"{sid}: hazard class / UN number supplied but cargo is not flagged hazardous (inconsistent).", f"Confirm the hazard status of {sid}.")
    if not i["ambient"] and i["temp"] is None:
        acc.flag(S.REVIEW_REQUIRED, f"{sid}: temperature requirement '{i['s'].temperature_req}' could not be interpreted.", f"State a clear temperature range for {sid}.")
    if cat == "Refrigerated" and i["temp"] is None:
        acc.flag(S.REVIEW_REQUIRED, f"{sid}: refrigerated cargo without a usable temperature set-point.", f"Provide the required temperature range for {sid}.")
    if "temperature controlled" in i["known"] and i["temp"] is None:
        acc.flag(S.REVIEW_REQUIRED, f"{sid}: needs temperature control but no set-point is given.", f"Provide the temperature range for {sid}.")
    if i["temp"]:
        acc.actions.append(f"{sid} needs a temperature-controlled vehicle holding {i['temp'][0]:g} to {i['temp'][1]:g} C.")
    if i["unknown"]:
        acc.flag(S.REVIEW_REQUIRED, f"{sid}: unrecognised handling requirement(s): {', '.join(i['unknown'])}.", f"Clarify the handling requirements of {sid}.")
    if cat in PACKAGING_EXPECTED and cat != "Hazardous" and not i["packaging"]:
        acc.flag(S.CONDITIONAL, f"{sid}: {cat} cargo with no packaging information.", f"Obtain packaging details for {sid}.")
    if cat == "Fragile" or "fragile" in i["known"]:
        if not (i["packaging"] and i["known"] & {"do not stack", "secure tightly", "keep upright"}):
            acc.flag(S.CONDITIONAL, f"{sid}: fragile cargo with insufficient packaging/securing information.", f"Confirm packaging and securing method for {sid}.")
    if cat == "Oversized":
        acc.flag(S.CONDITIONAL, f"{sid}: oversized cargo needs dimension, securing and route-permit confirmation.", f"Confirm dimensions, securing and permits for {sid}.")
    if not i["haz"] and cat is not None and looks_like_chemical(i["s"].cargo_name, getattr(i["s"], "subcategory", None)):
        acc.flag(S.REVIEW_REQUIRED, f"{sid}: chemical-like cargo is not classified as hazardous.", f"Verify the hazard classification of {sid}.")


def _check_pair(a: dict, b: dict, acc: _Acc) -> None:
    pair = f"{a['id']} + {b['id']}"
    ca, cb, ka, kb = a["cat"], b["cat"], a["known"], b["known"]
    food_a, food_b = ca in FOOD_SENSITIVE, cb in FOOD_SENSITIVE
    if (food_a and b["chem"]) or (food_b and a["chem"]):
        acc.flag(S.BLOCKED, f"{pair}: food/perishable cargo must not share a load with hazardous or unverified chemical cargo.", "Ship food and chemical cargo on separate vehicles.")
    if a["haz"] and b["haz"]:
        ha, hb = a["hclass"], b["hclass"]
        if not (ha in VALID_HAZARD_CLASSES and hb in VALID_HAZARD_CLASSES and a["un"] and b["un"]):
            acc.flag(S.REVIEW_REQUIRED, f"{pair}: hazardous cargo without sufficient classification data to assess segregation.", "Complete hazard classification for both loads before any co-loading decision.")
        elif frozenset((ha, hb)) in BLOCKED_CLASS_PAIRS:
            acc.flag(S.BLOCKED, f"{pair}: hazard classes {ha} and {hb} (flammable + oxidiser) must not be co-loaded.", "Ship separately.")
        elif ha == hb:
            acc.flag(S.CONDITIONAL, f"{pair}: same hazard class ({ha}); quantity limits and securing must be confirmed.", "Confirm quantity limits and securing with a DG specialist.")
        else:
            acc.flag(S.REVIEW_REQUIRED, f"{pair}: different hazard classes ({ha}, {hb}); the prototype segregation table is not sufficient.", "Obtain a segregation assessment from a licensed DG specialist.")
    ta, tb = a["temp"], b["temp"]
    if ta and tb:
        if max(ta[0], tb[0]) > min(ta[1], tb[1]):
            acc.flag(S.BLOCKED, f"{pair}: incompatible temperature requirements ({ta[0]:g}..{ta[1]:g} C vs {tb[0]:g}..{tb[1]:g} C).", "Ship separately or use separate temperature zones.")
    elif ta or tb:
        other = b if ta else a
        acc.flag(S.CONDITIONAL, f"{pair}: temperature-controlled cargo shares the load with ambient cargo ({other['id']}).", f"Confirm {other['id']} tolerates the reefer set-point and compartments are separated.")
    if ("strong odor" in ka and (food_b or "odor sensitive" in kb)) or ("strong odor" in kb and (food_a or "odor sensitive" in ka)):
        acc.flag(S.BLOCKED, f"{pair}: strong-odour cargo conflicts with odour-sensitive / food cargo.", "Ship separately.")
    sensitive = lambda i: i["cat"] in ("Fragile", "Electronics") or bool(i["known"] & {"fragile", "do not stack"})  # noqa: E731
    if ("heavy" in ka and sensitive(b)) or ("heavy" in kb and sensitive(a)):
        acc.flag(S.CONDITIONAL, f"{pair}: heavy cargo with fragile / do-not-stack cargo (crushing risk).", "Confirm separate stowage so heavy cargo is never stacked on fragile cargo.")
    if (ca == "Liquids" and cb in ("Electronics", "Fragile")) or (cb == "Liquids" and ca in ("Electronics", "Fragile")):
        acc.flag(S.CONDITIONAL, f"{pair}: liquid cargo with electronics/fragile cargo (leak risk).", "Confirm leak containment and separate stowage.")
    if ("keep dry" in ka and cb == "Liquids") or ("keep dry" in kb and ca == "Liquids"):
        acc.flag(S.CONDITIONAL, f"{pair}: moisture-sensitive cargo next to liquid cargo (leak risk).", "Confirm leak containment and separate stowage.")
    if ("ventilated" in ka and tb) or ("ventilated" in kb and ta):
        acc.flag(S.CONDITIONAL, f"{pair}: ventilation requirement conflicts with temperature-controlled cargo.", "Confirm how both requirements will be met.")


def screen(shipments: Iterable) -> Screening:
    """Screen one shipment or a whole group; returns the most restrictive result."""
    ships = list(shipments)
    if not ships:
        raise ValueError("At least one shipment is required for screening")
    infos = [_info(s) for s in ships]
    acc = _Acc()
    for i in infos:
        _check_one(i, acc)
    cells: dict = {}
    for a, b in combinations(infos, 2):
        pacc = _Acc()
        _check_pair(a, b, pacc)
        acc.status = max(acc.status, pacc.status, key=lambda x: SAFETY_SEVERITY[x])
        acc.reasons += pacc.reasons
        acc.actions += pacc.actions
        key = tuple(sorted((a["cat"] or str(a["raw_cat"]), b["cat"] or str(b["raw_cat"]))))
        cell = cells.setdefault(key, {"status": S.APPROVED_FOR_REVIEW, "notes": []})
        cell["status"] = max(cell["status"], pacc.status, key=lambda x: SAFETY_SEVERITY[x])
        cell["notes"] += pacc.reasons
    if len(infos) == 1:
        c = infos[0]["cat"] or str(infos[0]["raw_cat"])
        cells[(c, c)] = {"status": acc.status, "notes": list(acc.reasons)}
    if acc.status == S.APPROVED_FOR_REVIEW and not acc.reasons:
        acc.reasons = ["No incompatibility identified by the configured prototype checks."]
        acc.actions.append("Operator to verify the manifest, packaging and securing before dispatch.")
    matrix = [
        {"cargoA": k[0], "cargoB": k[1], "compatible": v["status"] == S.APPROVED_FOR_REVIEW,
         "note": "; ".join(distinct(v["notes"])) or "No incompatibility identified by prototype rules."}
        for k, v in sorted(cells.items())
    ]
    return Screening(
        status=acc.status, reasons=distinct(acc.reasons), warnings=[DISCLAIMER],
        required_actions=distinct(acc.actions),
        handling_concerns=[r.split("] ", 1)[-1] for r in distinct(acc.reasons) if not r.startswith("No incompat")],
        categories=distinct([i["cat"] or str(i["raw_cat"]) for i in infos]),
        shipment_ids=[i["id"] for i in infos], matrix=matrix,
    )
