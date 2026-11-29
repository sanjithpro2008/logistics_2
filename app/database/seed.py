"""Sample-data seeding. The generation logic lives in app.services.simulator (deterministic per seed)."""
from __future__ import annotations

from app.core.config import get_settings


def seed_if_empty(db) -> dict:
    """Generate the default simulated dataset only when the database holds no trucks or shipments."""
    from app.services.simulator import generate_dataset, has_data

    if has_data(db):
        return {"seeded": False, "message": "Database already contains data."}
    result = generate_dataset(db, seed=get_settings().default_sim_seed)
    return {"seeded": True, **result}
