from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from app.api.dependencies import DbSession
from app.core.errors import not_found
from app.models.entities import Assignment
from app.schemas.assignment import AssignmentCreate, AssignmentOut, AssignmentResult
from app.services.assignment_service import assign_truck
from app.services.serializers import assignment_out

router = APIRouter(prefix="/assignments", tags=["Assignments"])


@router.post("", response_model=AssignmentResult, status_code=201, summary="Assign a truck to a shipment group")
def create_assignment(body: AssignmentCreate, db: DbSession):
    """Validates shipment + truck availability, weight/volume capacity, route/timing feasibility and RE-RUNS the cargo
    safety screening (including cargo already on the truck) before anything is stored. Failures change nothing and return
    a structured error: 404 not found, 409 conflict (already assigned / truck unavailable / safety hold), 422 infeasible."""
    a, match = assign_truck(db, body.truck_id, group_id=body.group_id, shipment_ids=body.shipment_ids)
    msg = f"Truck {a.truck_id} successfully assigned to group {a.group_id}."
    if a.warnings:
        msg += " Conditional safety screening: complete the listed operator checks before dispatch."
    return {"success": True, "assignmentId": a.id, "truckId": a.truck_id, "groupId": a.group_id or "", "message": msg,
            "assignment": {**assignment_out(a), "match": match}}


@router.get("", response_model=list[AssignmentOut], summary="List assignments")
def list_assignments(db: DbSession, kind: Optional[str] = Query(None, description="forward | return"), truck_id: Optional[str] = None,
                     status: Optional[str] = None):
    q = db.query(Assignment).order_by(Assignment.id)
    if kind:
        q = q.filter(Assignment.kind == kind)
    if truck_id:
        q = q.filter(Assignment.truck_id == truck_id)
    if status:
        q = q.filter(Assignment.status == status)
    return [assignment_out(a) for a in q.all()]


@router.get("/{assignment_id}", response_model=AssignmentOut, summary="Get one assignment")
def get_assignment(assignment_id: str, db: DbSession):
    a = db.get(Assignment, assignment_id)
    if not a:
        raise not_found("Assignment", assignment_id)
    return assignment_out(a)
