"""Load urgency: how tight is the delivery deadline compared with the time the transport itself needs?

slack = (deadline - max(now, pickup start)) - (estimated driving + loading + unloading time)

  Critical  slack under 6 h, or the pickup window has already closed
  High      slack under 24 h
  Normal    everything else

Pure functions (no database access). Distances/times are the same ESTIMATES used by the matching engines.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.core.config import get_settings
from app.utils.helpers import utcnow
from app.utils.routing import city_km, travel_hours

CRITICAL_SLACK_H = 6.0
HIGH_SLACK_H = 24.0
RANK = {"Critical": 0, "High": 1, "Normal": 2}


def urgency_of(s, now: Optional[datetime] = None) -> dict:
    now = now or utcnow()
    cfg = get_settings()
    try:
        drive_h = travel_hours(city_km(s.origin, s.destination))
    except ValueError:  # unknown city - treat as zero driving time rather than failing a list call
        drive_h = 0.0
    need_h = drive_h + cfg.loading_hours + cfg.unloading_hours
    start = max(now, s.pickup_start)
    slack = (s.delivery_deadline - start).total_seconds() / 3600 - need_h
    window_passed = now > s.pickup_end

    if window_passed:
        level, note = "Critical", "Pickup window has already closed - re-schedule this load"
    elif slack < 0:
        level, note = "Critical", "Deadline cannot be met even if a truck leaves now"
    elif slack < CRITICAL_SLACK_H:
        level, note = "Critical", f"Only {slack:.0f} h of slack - assign a truck now"
    elif slack < HIGH_SLACK_H:
        level, note = "High", f"{slack:.0f} h of slack - assign soon"
    else:
        level, note = "Normal", "Plenty of time"
    return {
        "level": level,
        "rank": RANK[level],
        "slackHours": round(slack, 1),
        "hoursToDeadline": round((s.delivery_deadline - now).total_seconds() / 3600, 1),
        "pickupWindowPassed": window_passed,
        "note": note,
    }
