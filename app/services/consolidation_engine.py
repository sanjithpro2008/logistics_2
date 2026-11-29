"""Shipment consolidation: a transparent greedy heuristic (no ML).

For each seed shipment we grow a group by adding compatible shipments (nearby pickups, same/near
destination zone or route corridor), keeping a candidate ONLY if all of these hold:
  pickup windows & travel feasible -> delivery deadlines met -> fits a vehicle (weight AND volume)
  -> safety screening is not BLOCKED / REVIEW_REQUIRED.
Candidates are ranked by estimated savings; non-overlapping best groups are selected over up to
three passes. Held (REVIEW_REQUIRED) and Blocked combinations are recorded for transparency but are
never recommended, and a score never overrides them.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from app.core.config import get_settings
from app.core.constants import GROUP_HELD, GROUP_RECOMMENDED, ScreeningStatus as S
from app.models.entities import ConsolidationGroup, Meta, Shipment
from app.services.cost_engine import group_cost, needs_reefer, vehicle_for
from app.services.safety_engine import Screening, screen
from app.services.truck_matching_engine import best_truck_id
from app.streaming import event_producer as ev
from app.utils.distance import project_on_segment
from app.utils.helpers import next_id, utcnow
from app.utils.routing import city_km, coords, missed_deadlines, plan_route, route_label, schedule

GROUP_BLOCKED = "Blocked"
MAX_BLOCKED_EXAMPLES = 3


@dataclass
class Candidate:
    shipments: list
    plan: dict
    screening: Screening
    vehicle: str
    costs: dict
    sched: dict
    start: datetime

    @property
    def key(self) -> frozenset:
        return frozenset(s.id for s in self.shipments)


def _compatible(a, b, cfg) -> bool:
    """Compatible pickup area AND compatible destination zone / route corridor."""
    long_, short = (a, b) if city_km(a.origin, a.destination) >= city_km(b.origin, b.destination) else (b, a)
    la, lb = coords(long_.origin), coords(long_.destination)
    if city_km(a.origin, b.origin) > cfg.pickup_radius_km:
        d, raw, _ = project_on_segment(coords(short.origin), la, lb)
        if not (d <= cfg.corridor_tolerance_km * 0.5 and -0.05 <= raw <= 0.7):
            return False
    if city_km(a.destination, b.destination) <= cfg.dest_radius_km:
        return True
    d, raw, _ = project_on_segment(coords(short.destination), la, lb)
    return d <= cfg.corridor_tolerance_km * 0.5 and 0.2 <= raw <= 1.05


def evaluate_group(group: list, now: datetime) -> Optional[Candidate]:
    """Feasibility (time + capacity) and costs. Returns None if infeasible; screening is attached."""
    plan = plan_route(group)
    first = [s for s in group if s.origin == plan["first"]]
    start = max(now, max(s.pickup_start for s in first))
    sched = schedule(plan, start, group)
    if sched["late"] or missed_deadlines(sched, group):
        return None
    veh = vehicle_for(sum(s.weight_kg for s in group), sum(s.volume_m3 for s in group), needs_reefer(group))
    if veh is None:
        return None
    return Candidate(group, plan, screen(group), veh, group_cost(group, plan["total_km"], veh), sched, start)


def _reasoning(c: Candidate) -> list:
    from app.core.constants import VEHICLE_TYPES

    cfg = get_settings()
    g = c.shipments
    tw, tv = sum(s.weight_kg for s in g), sum(s.volume_m3 for s in g)
    v = VEHICLE_TYPES[c.vehicle]
    origins = sorted({s.origin for s in g})
    dests = sorted({s.destination for s in g})
    slack = min((s.delivery_deadline - c.sched["drops"][s.destination]).total_seconds() / 3600 for s in g)
    return [
        f"{len(g)} shipments combined along {route_label(c.plan)} (estimated {c.plan['total_km']:.0f} km; straight-line x {cfg.route_multiplier} multiplier, not real road routing).",
        f"Pickups in {', '.join(origins)} are within the {cfg.pickup_radius_km:.0f} km pickup radius or on the same corridor; drops in {', '.join(dests)} share a destination zone/corridor.",
        f"Pickup windows overlap/are reachable in sequence; every delivery meets its deadline (smallest slack {slack:.1f} h).",
        f"Combined {tw:.0f} kg / {tv:.1f} m3 fits one {c.vehicle} ({100 * tw / v['max_weight_kg']:.0f}% weight, {100 * tv / v['max_volume_m3']:.0f}% volume utilisation).",
        f"Cargo screening: {c.screening.status.value} - {c.screening.reasons[0] if c.screening.reasons else ''}",
        f"Estimated shared cost INR {c.costs['sharedTotal']:.0f} vs INR {c.costs['individualTotal']:.0f} separately (saves {c.costs['savingsPct']:.1f}%). Illustrative estimates, not quotes.",
    ]


def run_consolidation(db, max_group_size: Optional[int] = None, now: Optional[datetime] = None,
                      shipment_ids: Optional[list] = None, include_held: bool = True) -> list:
    cfg = get_settings()
    now = now or utcnow()
    max_size = max_group_size or cfg.max_group_size
    # 1) drop previous OPEN recommendations and free their shipments (assigned groups are untouched)
    for g in db.query(ConsolidationGroup).filter(ConsolidationGroup.status.in_([GROUP_RECOMMENDED, GROUP_HELD, GROUP_BLOCKED])).all():
        for sid in g.shipment_ids or []:
            m = db.get(Shipment, sid)
            if m and m.status == "Consolidated":
                m.status, m.group_id = "Available", None
        db.delete(g)
    db.flush()
    # 2) candidate pool: Available, screened OK individually, forward cargo, pickup not missed
    q = db.query(Shipment).filter(Shipment.status == "Available", Shipment.return_load.is_(False)).order_by(Shipment.id)
    pool = [s for s in q.all() if s.compatibility_status in (S.APPROVED_FOR_REVIEW.value, S.CONDITIONAL.value)
            and s.pickup_end >= now and (shipment_ids is None or s.id in shipment_ids)]
    stats = {"poolSize": len(pool), "candidatesEvaluated": 0, "blockedCombinations": 0, "reviewCombinations": 0, "infeasibleCombinations": 0}
    held: dict = {}
    blocked: dict = {}

    def build(seed, remaining) -> list:
        group = [seed]
        near = [x for x in remaining if x.id != seed.id and _compatible(seed, x, cfg)]
        near.sort(key=lambda x: (city_km(seed.origin, x.origin) + city_km(seed.destination, x.destination), x.id))
        for x in near:
            if len(group) >= max_size:
                break
            if not all(_compatible(m, x, cfg) for m in group):
                continue
            stats["candidatesEvaluated"] += 1
            cand = evaluate_group(group + [x], now)
            if cand is None:
                stats["infeasibleCombinations"] += 1
            elif cand.screening.status == S.BLOCKED:
                stats["blockedCombinations"] += 1
                blocked.setdefault(cand.key, cand)
            elif cand.screening.status == S.REVIEW_REQUIRED:
                stats["reviewCombinations"] += 1
                held.setdefault(cand.key, cand)
            else:
                group = group + [x]
        return group

    selected: list = []
    remaining = list(pool)
    for _ in range(3):
        cands: dict = {}
        for seed in remaining:
            g = build(seed, remaining)
            if len(g) >= 2:
                c = evaluate_group(g, now)
                if c and c.screening.passes and c.costs["savings"] > 0 and c.costs["savingsPct"] >= cfg.min_savings_pct:
                    cands.setdefault(c.key, c)
        chosen, used = [], set()
        for c in sorted(cands.values(), key=lambda c: (-c.costs["savings"], -len(c.shipments), sorted(c.key))):
            if not (c.key & used):
                chosen.append(c)
                used |= c.key
        if not chosen:
            break
        selected += chosen
        remaining = [s for s in remaining if s.id not in used]

    # 3) persist
    existing = [r[0] for r in db.query(ConsolidationGroup.id).all()]
    out: list = []

    def persist(c: Candidate, status: str) -> ConsolidationGroup:
        gid = next_id("GRP-", existing)
        existing.append(gid)
        sc = c.screening
        row = ConsolidationGroup(
            id=gid, shipment_ids=[s.id for s in c.shipments], origin=c.plan["first"], destination=c.plan["last"],
            stops=[x for i, (x, _) in enumerate(c.plan["stops"]) if i == 0 or c.plan["stops"][i - 1][0] != x],
            total_weight_kg=sum(s.weight_kg for s in c.shipments), total_volume_m3=round(sum(s.volume_m3 for s in c.shipments), 2),
            distance_km=c.plan["total_km"], screening_status=sc.status.value, screening=sc.to_dict(),
            shared_cost=c.costs["sharedTotal"], individual_cost=c.costs["individualTotal"], savings=c.costs["savings"],
            savings_pct=c.costs["savingsPct"], vehicle_type=c.vehicle, status=status, reasoning=_reasoning(c), cost_detail=c.costs,
        )
        db.add(row)
        db.flush()
        return row

    for c in sorted(selected, key=lambda c: -c.costs["savings"]):
        row = persist(c, GROUP_RECOMMENDED)
        row.suggested_truck_id = best_truck_id(db, c.shipments, now)
        for s in c.shipments:
            s.status, s.group_id = "Consolidated", row.id
        out.append(row)
    if include_held:
        taken = {k for c in selected for k in c.key}
        for c in sorted((h for h in held.values() if not (h.key & taken) or True), key=lambda c: -c.costs["savings"])[: cfg.max_held_groups]:
            out.append(persist(c, GROUP_HELD))
        for c in sorted(blocked.values(), key=lambda c: (len(c.shipments), -c.costs["savings"]))[:MAX_BLOCKED_EXAMPLES]:
            out.append(persist(c, GROUP_BLOCKED))
    stats.update({"groupsRecommended": len(selected), "heldGroups": sum(1 for g in out if g.status == GROUP_HELD),
                  "blockedExamples": sum(1 for g in out if g.status == GROUP_BLOCKED), "ranAt": now.isoformat() + "Z"})
    meta = db.get(Meta, "last_consolidation_run")
    if meta:
        meta.value = stats
    else:
        db.add(Meta(key="last_consolidation_run", value=stats))
    for g in out:
        ev.publish(db, ev.CONSOLIDATION_CREATED, {"groupId": g.id, "shipmentIds": g.shipment_ids, "status": g.status, "savings": g.savings})
        ev.publish(db, ev.SAFETY_SCREENING_COMPLETED, {"groupId": g.id, "status": g.screening_status})
    db.commit()
    return out
