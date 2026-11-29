"""LoadLoop backend - FastAPI application entry point.

Run from the backend directory:  uvicorn app.main:app --reload --port 8000
Swagger UI: http://localhost:8000/docs
"""
from __future__ import annotations

import json
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import (
    admin,
    analytics,
    assignments,
    availability,
    consolidation,
    costs,
    dashboard,
    fleet,
    return_loads,
    safety,
    shipments,
    simulation,
    trucks,
)
from app.core.config import get_settings
from app.core.errors import APIError, error_body
from app.database.database import SessionLocal, init_db
from app.streaming.condense_adapter import get_adapter, reset_adapter

log = logging.getLogger("loadloop")


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = get_settings()
    init_db()
    if cfg.auto_seed:
        from app.database.seed import seed_if_empty

        db = SessionLocal()
        try:
            log.info("AUTO_SEED: %s", seed_if_empty(db))
        finally:
            db.close()
    adapter = get_adapter()
    log.info("Streaming: %s", adapter.status()["note"])
    stop = threading.Event()
    thread = None
    if cfg.condense_consume and adapter.status().get("isCondense"):
        from app.streaming.event_consumer import run_condense_consumer

        thread = threading.Thread(target=run_condense_consumer, args=(stop,), daemon=True, name="condense-consumer")
        thread.start()
    try:
        yield
    finally:
        stop.set()
        if thread:
            thread.join(timeout=3)
        reset_adapter()


def create_app() -> FastAPI:
    cfg = get_settings()
    app = FastAPI(
        title=cfg.app_name,
        version="1.0.0",
        description=(
            "Hackathon prototype backend. All trucks, shipments, locations, distances and costs are SIMULATED or ESTIMATED "
            "(city-level coordinates, no real GPS, no market quotations). Safety screening is a PRELIMINARY prototype screen, "
            "not dangerous-goods certification."
        ),
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(APIError)
    async def _api_error(_: Request, exc: APIError):
        return JSONResponse(status_code=exc.status_code, content=error_body(exc.code, exc.message, exc.details))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        details = json.loads(json.dumps(exc.errors(), default=str))
        parts = []
        for e in details[:3]:
            loc = ".".join(str(x) for x in e.get("loc", []) if x not in ("body", "query"))
            parts.append(f"{loc}: {e.get('msg')}" if loc else str(e.get("msg")))
        return JSONResponse(status_code=422, content=error_body("VALIDATION_ERROR", "Invalid request: " + "; ".join(parts), details))

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException):
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(status_code=exc.status_code, content=error_body(code, str(exc.detail)))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):  # pragma: no cover
        log.exception("Unhandled error")
        return JSONResponse(status_code=500, content=error_body("INTERNAL_ERROR", "Unexpected server error.", type(exc).__name__))

    for module in (dashboard, trucks, fleet, availability, admin, shipments, simulation, safety, consolidation, assignments, return_loads, costs, analytics):
        app.include_router(module.router, prefix=cfg.api_prefix)

    @app.get("/", include_in_schema=False)
    def root():
        return {"service": cfg.app_name, "docs": "/docs", "api": cfg.api_prefix, "health": f"{cfg.api_prefix}/health"}

    return app


app = create_app()
