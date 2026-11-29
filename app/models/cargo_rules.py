"""Prototype cargo screening rule data (pure data, no framework imports).

DISCLAIMER: These are deliberately conservative, simplified PROTOTYPE rules. They are NOT
IMDG / ADR / TAC / Indian dangerous-goods regulations and must never be used to certify cargo.
"""
from __future__ import annotations

import re

KNOWN_CATEGORIES = [
    "General", "Refrigerated", "Hazardous", "Fragile", "Oversized", "Liquids", "Electronics", "Food",
]
CANONICAL_CATEGORY = {c.lower(): c for c in KNOWN_CATEGORIES}

# Categories treated as food / perishable (contamination-sensitive)
FOOD_SENSITIVE = {"Food", "Refrigerated"}

# Categories where packaging info is expected
PACKAGING_EXPECTED = {"Fragile", "Electronics", "Liquids", "Food", "Refrigerated", "Hazardous"}

# Hazard classes the prototype recognises (class + division where relevant)
VALID_HAZARD_CLASSES = {"1", "2.1", "2.2", "2.3", "3", "4.1", "4.2", "4.3", "5.1", "5.2", "6.1", "6.2", "7", "8", "9"}

# Classes the prototype refuses to handle at all
OUT_OF_SCOPE_CLASSES = {"1", "7"}  # explosives, radioactive

FLAMMABLE_CLASSES = {"2.1", "3", "4.1"}
OXIDIZER_CLASSES = {"5.1", "5.2"}

# Explicitly incompatible class pairs (very small, conservative subset)
BLOCKED_CLASS_PAIRS = {frozenset((f, o)) for f in FLAMMABLE_CLASSES for o in OXIDIZER_CLASSES}

# Normalised handling tokens and their synonyms
HANDLING_SYNONYMS = {
    "fragile": "fragile", "handle with care": "fragile",
    "do not stack": "do not stack", "no stacking": "do not stack", "non-stackable": "do not stack",
    "keep upright": "keep upright", "this side up": "keep upright", "upright": "keep upright",
    "keep dry": "keep dry", "protect from moisture": "keep dry", "moisture sensitive": "keep dry",
    "heat sensitive": "heat sensitive", "keep away from heat": "heat sensitive",
    "strong odor": "strong odor", "strong odour": "strong odor", "odorous": "strong odor",
    "odor sensitive": "odor sensitive", "odour sensitive": "odor sensitive",
    "ventilated": "ventilated", "ventilation required": "ventilated",
    "secure tightly": "secure tightly", "lash securely": "secure tightly",
    "heavy": "heavy", "heavy load": "heavy",
    "temperature controlled": "temperature controlled", "cold chain": "temperature controlled",
    "forklift required": "forklift required",
}
IGNORABLE_HANDLING = {"none", "standard", "n/a", "na", "no", "normal"}

_CHEMICAL_RE = re.compile(
    r"\b(chemicals?|acids?|solvents?|pesticides?|insecticides?|fertili[sz]ers?|reagents?|bleach|"
    r"caustic|thinners?|oxidi[sz]ers?|peroxide)\b",
    re.I,
)


def looks_like_chemical(*texts: str) -> bool:
    """Keyword heuristic used ONLY to be conservative around food (never to approve cargo)."""
    return any(t and _CHEMICAL_RE.search(t) for t in texts)


def normalize_handling(items) -> tuple:
    """Return (known_tokens:set[str], unknown:list[str])."""
    known, unknown = set(), []
    for raw in items or []:
        t = str(raw).strip().lower()
        if not t or t in IGNORABLE_HANDLING:
            continue
        if t in HANDLING_SYNONYMS:
            known.add(HANDLING_SYNONYMS[t])
        else:
            unknown.append(str(raw).strip())
    return known, unknown
