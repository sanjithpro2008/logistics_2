# LoadLoop Backend

Smart freight matching & cost reduction - hackathon prototype backend (FastAPI + SQLAlchemy + SQLite).

> **Everything is simulated or estimated.** Trucks, businesses, drivers and registrations are invented; truck
> positions are interpolated between city-level coordinates (no GPS); distances are `straight-line x 1.3` estimates
> (not road routing); costs come from an illustrative rate card (not market quotations). Cargo safety screening is a
> **preliminary prototype screen, not dangerous-goods certification**.

## Where this goes

```
LoadLoop/
├── frontend/     <- Bolt project (separate)
├── backend/      <- this folder
└── README.md
```

## Install

Python 3.11+ is required.

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate          # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env          # optional (macOS/Linux: cp .env.example .env)
```

## Run

From the `backend` directory:

```bash
uvicorn app.main:app --reload --port 8000
```

* Swagger UI: http://localhost:8000/docs
* Health: http://localhost:8000/api/v1/health
* The SQLite file is created at `backend/data/loadloop.db`. The database starts **empty** unless `AUTO_SEED=true`.

## Generate sample data

```bash
# 20 trucks, 60 shipment requests + 14 return cargo, deterministic for the seed (replaces existing data)
curl -X POST http://localhost:8000/api/v1/simulation/generate -H "Content-Type: application/json" -d "{\"seed\": 42, \"replace\": true}"
```

* Same `seed` (+ same `start_time`) -> identical dataset.
* Without `replace`, an existing dataset is **never duplicated**: nothing happens unless you pass `count=N` (appends N shipments, no new trucks).
* After generating, consolidation and return-load search are run so the dashboard has data (`"run_engines": false` to skip).
* `POST /simulation/reset` clears everything. `POST /simulation/tick` advances the simulation.

## Test

```bash
cd backend
pytest
```

Tests use an in-memory SQLite database and the local simulated stream, so they never touch `data/loadloop.db` and need no credentials.

## API (prefix `/api/v1`)

| Area | Endpoints |
|---|---|
| Dashboard / health | `GET /dashboard`, `GET /health` |
| Trucks | `GET /trucks`, `GET /trucks/{id}`, `POST /trucks`, `GET /trucks/matches?group_id=...` or `?shipment_ids=A,B` (`&explain=true` shows rejected trucks) |
| Shipments | `GET /shipments`, `GET /shipments/{id}`, `POST /shipments`, `DELETE /shipments/{id}` (soft cancel) |
| Simulation | `POST /simulation/generate`, `/reset`, `/tick`; `GET /simulation/status`, `/events` |
| Safety | `POST /safety/check` (`group_id` or `shipment_ids`; neither = all groups) |
| Consolidation | `POST /consolidation/run`, `GET /consolidation/groups`, `/groups/{id}`, `/summary` |
| Assignments | `POST /assignments`, `GET /assignments`, `GET /assignments/{id}` |
| Return loads | `POST /return-loads/search`, `GET /return-loads`, `POST /return-loads/assign` |
| Costs | `GET /costs/{group_id}`, `POST /costs/estimate` |
| Analytics | `GET /analytics`, `/analytics/costs`, `/analytics/utilization`, `/analytics/safety` |

Errors always look like `{"success": false, "message": "...", "error": {"code": "...", "message": "...", "details": ...}}`
(404 `NOT_FOUND`, 409 conflicts such as `SHIPMENT_ALREADY_ASSIGNED` / `SAFETY_BLOCKED`, 422 `VALIDATION_ERROR` / `CAPACITY_EXCEEDED`).

### Sample requests

```bash
# create a shipment (screened immediately; unknown/unclassified cargo is held as Pending / REVIEW_REQUIRED)
curl -X POST localhost:8000/api/v1/shipments -H "Content-Type: application/json" -d '{
  "businessName":"Kongu Textiles","cargoName":"Cotton yarn bales","category":"General","weightKg":400,"volumeM3":2.5,
  "origin":"Coimbatore","destination":"Chennai","pickupWindowStart":"2030-01-06T08:00:00","deliveryDeadline":"2030-01-08T08:00:00",
  "handlingRequirements":["keep dry"],"packaging":"Woven bales"}'

curl -X POST localhost:8000/api/v1/consolidation/run
curl -X POST localhost:8000/api/v1/safety/check -H "Content-Type: application/json" -d '{"shipment_ids":["SHP-1001","SHP-1002"]}'
curl "localhost:8000/api/v1/trucks/matches?group_id=GRP-001"
curl -X POST localhost:8000/api/v1/assignments -H "Content-Type: application/json" -d '{"truck_id":"TRK-001","group_id":"GRP-001"}'
curl -X POST localhost:8000/api/v1/return-loads/search -H "Content-Type: application/json" -d '{}'
curl localhost:8000/api/v1/costs/GRP-001
```

## How the engines decide

* **Safety first.** Status is the most restrictive finding: `BLOCKED > REVIEW_REQUIRED > CONDITIONAL > APPROVED_FOR_REVIEW`.
  Unknown categories, unclassified hazardous cargo and inconsistent data are `REVIEW_REQUIRED`; food + chemicals, flammable + oxidiser
  and incompatible temperatures are `BLOCKED`. `APPROVED_FOR_REVIEW` only means "no incompatibility found by the prototype rules".
  Screening runs before consolidation, before truck ranking, again at assignment time, and for return loads. No score can override it.
* **Consolidation:** greedy heuristic - compatible pickup area and destination zone/corridor, pickup windows, delivery deadlines,
  weight **and** volume (smallest fitting vehicle), screening, then ranked by estimated savings. `max_group_size` is configurable.
* **Truck matching:** hard constraints (status, capacity, reefer, route, timing, safety) are applied first, then a weighted score:
  route 40 / capacity 25 / time 20 / detour 15 (configurable via `SCORE_WEIGHT_*`).
* **Return loads:** only trucks In Transit / Unloading / Returning are considered (an Available truck is never assumed to be returning);
  capacity already booked on the return leg is respected; same safety rules as forward cargo.
* **Costs:** `base + per-km x distance (+ detour) + handling`. Shared cost is allocated as `0.7 x weight share + 0.3 x volume share`
  (`ALLOCATION_WEIGHT_FACTOR`) in integer paise (largest-remainder), so allocations always sum exactly to the trip cost.

## Frontend connection

The Bolt frontend should call `http://localhost:8000/api/v1` (CORS allows `localhost:5173` and `localhost:3000`; change with `CORS_ORIGINS`).
Responses use camelCase keys and are a superset of the frontend's TypeScript types. Shipment `status` uses the frontend vocabulary
(`Approved`, `Safety Review`, ...); the canonical backend status is `shipmentStatus`.

## Streaming (Condense)

Events: `TRUCK_LOCATION_UPDATED, SHIPMENT_CREATED, SHIPMENT_UPDATED, TRUCK_STATUS_CHANGED, CONSOLIDATION_CREATED, TRUCK_ASSIGNED,
RETURN_LOAD_MATCHED, SAFETY_SCREENING_COMPLETED`. Flow: generate -> serialize (JSON) -> publish (adapter) -> consume -> update stored state + event log
(`GET /simulation/events`). The simulator's `tick` changes truck/shipment state **only** through these events.

| Mode | How | Status |
|---|---|---|
| **Local simulated stream** (default, `STREAM_PROVIDER=local`) | in-process buffer + in-process consumer | Implemented and tested. **Not connected to Condense.** |
| **Condense** (`STREAM_PROVIDER=condense`) | mirrors every event to a Kafka-protocol topic using `confluent-kafka` (Condense is Kafka-native; no Condense-specific SDK is assumed) | Code written, **not verified against a live Condense workspace**. |

To try Condense: `pip install confluent-kafka`, then set `CONDENSE_BOOTSTRAP_SERVERS`, `CONDENSE_SASL_USERNAME`, `CONDENSE_SASL_PASSWORD`,
`CONDENSE_TOPIC` (and `CONDENSE_SSL_CA_LOCATION` if needed) **from your Condense workspace**. `CONDENSE_CONSUME=true` also starts a background consumer
for events produced by other instances. If anything is missing or unreachable, the backend falls back to the local stream and
`GET /api/v1/health` -> `streaming.activeMode` tells you which mode is really active (`local-simulated` or `condense-kafka`).

## Limitations

* City-level coordinates for 8 cities only; distances are estimated, not road routing; no live traffic.
* Safety rules are a small conservative prototype table, not IMDG/ADR/Indian DG regulations.
* Heuristic (greedy) consolidation, not an optimal solver. Single-process SQLite; no authentication.
* Models live in `app/models/entities.py` (one file) rather than one file per entity.
