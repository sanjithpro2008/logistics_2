"""Small pure helpers (no framework imports)."""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

_AMBIENT = {"", "ambient", "none", "n/a", "na", "normal", "room temperature", "no", "not required"}
_RANGE_RE = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*(?:°\s*c|c)?\s*(?:to|–|—|-|~)\s*(-?\d+(?:\.\d+)?)", re.I
)
_NUM_RE = re.compile(r"(-?\d+(?:\.\d+)?)")
_CLASS_RE = re.compile(r"(\d(?:\.\d)?)")


def norm_reg(value: Optional[str]) -> str:
    """Registration number for comparison only: 'tn 38-ab 1234' and 'TN38AB1234' are the same plate."""
    return re.sub(r"[\s\-]+", "", value or "").upper()


def utcnow() -> datetime:
    """Naive UTC 'now' (all datetimes in the DB are naive UTC)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def iso_z(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.isoformat() + "Z" if dt.tzinfo is None else dt.isoformat()


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def round2(x: float) -> float:
    return round(float(x) + 0.0, 2)


def split_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        items = value
    else:
        items = re.split(r"[;,]", str(value))
    return [str(i).strip() for i in items if str(i).strip()]


def next_id(prefix: str, existing: Iterable[str], width: int = 3, start: int = 1) -> str:
    """Next sequential id like TRK-021 given existing ids."""
    best = start - 1
    for e in existing:
        m = re.search(r"(\d+)$", e or "")
        if m and (e or "").startswith(prefix):
            best = max(best, int(m.group(1)))
    return f"{prefix}{best + 1:0{width}d}"


def is_ambient_text(text: Optional[str]) -> bool:
    return (text or "").strip().lower() in _AMBIENT


def parse_temperature(text: Optional[str]) -> Optional[tuple]:
    """Parse a temperature requirement into (min_c, max_c). Returns None when there is no
    requirement OR the text cannot be interpreted - use is_ambient_text() to tell them apart."""
    if text is None or is_ambient_text(text):
        return None
    t = text.strip().lower()
    if "frozen" in t or "deep freeze" in t:
        return (-25.0, -15.0)
    m = _RANGE_RE.search(t)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        return (min(a, b), max(a, b))
    if any(k in t for k in ("chilled", "refrigerat", "cold chain", "cold")):
        return (2.0, 8.0)
    m = _NUM_RE.search(t)
    if m:  # single set-point -> +/- 2 C tolerance
        v = float(m.group(1))
        return (v - 2.0, v + 2.0)
    return None


def normalize_hazard_class(text: Optional[str]) -> Optional[str]:
    """'Class 3' -> '3', '2.1' -> '2.1', '1.4G' -> '1'. Returns None if nothing parseable."""
    if not text:
        return None
    m = _CLASS_RE.search(str(text))
    if not m:
        return None
    c = m.group(1)
    if c.startswith("1."):
        return "1"
    return c


def normalize_un(text: Optional[str]) -> Optional[str]:
    """'UN1263' / '1263' -> '1263' when it is a 4-digit UN number, else None."""
    if not text:
        return None
    m = re.fullmatch(r"\s*(?:UN)?\s*(\d{4})\s*", str(text), re.I)
    return m.group(1) if m else None


def distinct(seq: Iterable[Any]) -> list:
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def ceil_div(a: float, b: float) -> int:
    return max(1, int(math.ceil(a / b))) if b else 1
