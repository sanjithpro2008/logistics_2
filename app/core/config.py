"""Runtime configuration, read from environment variables (and an optional .env file).

All scoring weights, radii and cost parameters here are ILLUSTRATIVE prototype values.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

try:  # python-dotenv is optional at runtime
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

BASE_DIR = Path(__file__).resolve().parents[2]  # .../backend
DATA_DIR = BASE_DIR / "data"


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


def _i(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return int(default)


def _list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


@dataclass(frozen=True)
class Settings:
    app_name: str = "LoadLoop - Smart Freight Matching & Cost Reduction (prototype)"
    api_prefix: str = "/api/v1"
    database_url: str = ""
    cors_origins: tuple = ()
    default_sim_seed: int = 42

    # distance / time
    route_multiplier: float = 1.3
    avg_speed_kmh: float = 45.0
    loading_hours: float = 0.5
    unloading_hours: float = 0.25

    # consolidation
    max_group_size: int = 4
    pickup_radius_km: float = 120.0
    dest_radius_km: float = 120.0
    route_ratio: float = 1.5          # group route may be <= ratio * longest direct + slack
    route_slack_km: float = 60.0
    min_savings_pct: float = 3.0
    max_held_groups: int = 6

    # matching
    max_detour_km: float = 150.0
    corridor_tolerance_km: float = 150.0
    time_slack_norm_hours: float = 24.0
    w_route: float = 0.40
    w_capacity: float = 0.25
    w_time: float = 0.20
    w_detour: float = 0.15

    # cost
    allocation_weight_factor: float = 0.7
    handling_charge_per_shipment: float = 200.0

    # streaming
    stream_provider: str = "local"
    condense_bootstrap_servers: str = ""
    condense_security_protocol: str = "SASL_SSL"
    condense_sasl_mechanism: str = "PLAIN"
    condense_sasl_username: str = ""
    condense_sasl_password: str = ""
    condense_ssl_ca_location: str = ""
    condense_topic: str = "loadloop-events"
    condense_consumer_group: str = "loadloop-backend"
    condense_consume: bool = False   # also run a background consumer on the Condense topic
    auto_seed: bool = False          # generate sample data on startup if the DB is empty
    tracker_api_key: str = ""        # if set, GPS/status pings must send it in the X-Device-Key header
    admin_api_key: str = ""          # if set, /admin/* requires it in the X-Admin-Key header


@lru_cache
def get_settings() -> Settings:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    default_db = f"sqlite:///{(DATA_DIR / 'loadloop.db').as_posix()}"
    return Settings(
        database_url=os.getenv("DATABASE_URL", default_db),
        cors_origins=tuple(
            _list(
                "CORS_ORIGINS",
                "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173,http://127.0.0.1:3000",
            )
        ),
        default_sim_seed=_i("DEFAULT_SIM_SEED", 42),
        route_multiplier=_f("ROUTE_MULTIPLIER", 1.3),
        avg_speed_kmh=_f("AVG_TRUCK_SPEED_KMH", 45),
        max_group_size=_i("MAX_GROUP_SIZE", 4),
        pickup_radius_km=_f("PICKUP_RADIUS_KM", 120),
        dest_radius_km=_f("DEST_RADIUS_KM", 120),
        max_detour_km=_f("MAX_DETOUR_KM", 150),
        corridor_tolerance_km=_f("CORRIDOR_TOLERANCE_KM", 150),
        w_route=_f("SCORE_WEIGHT_ROUTE", 0.40),
        w_capacity=_f("SCORE_WEIGHT_CAPACITY", 0.25),
        w_time=_f("SCORE_WEIGHT_TIME", 0.20),
        w_detour=_f("SCORE_WEIGHT_DETOUR", 0.15),
        allocation_weight_factor=_f("ALLOCATION_WEIGHT_FACTOR", 0.7),
        handling_charge_per_shipment=_f("HANDLING_CHARGE_PER_SHIPMENT", 200),
        stream_provider=os.getenv("STREAM_PROVIDER", "local").strip().lower(),
        condense_bootstrap_servers=os.getenv("CONDENSE_BOOTSTRAP_SERVERS", ""),
        condense_security_protocol=os.getenv("CONDENSE_SECURITY_PROTOCOL", "SASL_SSL"),
        condense_sasl_mechanism=os.getenv("CONDENSE_SASL_MECHANISM", "PLAIN"),
        condense_sasl_username=os.getenv("CONDENSE_SASL_USERNAME", ""),
        condense_sasl_password=os.getenv("CONDENSE_SASL_PASSWORD", ""),
        condense_ssl_ca_location=os.getenv("CONDENSE_SSL_CA_LOCATION", ""),
        condense_topic=os.getenv("CONDENSE_TOPIC", "loadloop-events"),
        condense_consumer_group=os.getenv("CONDENSE_CONSUMER_GROUP", "loadloop-backend"),
        condense_consume=os.getenv("CONDENSE_CONSUME", "false").strip().lower() in ("1", "true", "yes"),
        auto_seed=os.getenv("AUTO_SEED", "false").strip().lower() in ("1", "true", "yes"),
        tracker_api_key=os.getenv("TRACKER_API_KEY", ""),
        admin_api_key=os.getenv("ADMIN_API_KEY", ""),
    )
