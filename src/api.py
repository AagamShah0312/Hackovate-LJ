"""HTTP API for the Smart Bus Optimization project.

This is the service that gets deployed to Render. It is a thin layer over the
same modules the CLI uses, so there is exactly one implementation of "where is
bus R1B2" and one implementation of "what is the optimised timetable".

Public (read-only) endpoints
    GET /health           liveness + whether the data pipeline has been run
    GET /api/routes       network definition (routes and stops)
    GET /api/state        live fleet positions (computed on request)
    GET /api/demand       actual vs predicted tickets, per route per hour
    GET /api/schedule     baseline and optimised timetables + KPI comparison
    GET /api/kpis         headline numbers for the dashboard header
    GET /docs             interactive OpenAPI docs

Admin (write) endpoints -- disabled unless ADMIN_TOKEN is set, and every one
requires ``Authorization: Bearer <token>``:

    POST   /api/admin/login            (password -> session token; public)
    POST   /api/admin/change-password  (authenticated)
    GET    /api/admin/status
    GET    /api/admin/network
    POST   /api/admin/buses
    PATCH  /api/admin/buses/{bus_id}
    DELETE /api/admin/buses/{bus_id}
    POST   /api/admin/routes
    PATCH  /api/admin/routes/{route_id}
    DELETE /api/admin/routes/{route_id}
    POST   /api/admin/routes/{route_id}/stops
    PUT    /api/admin/routes/{route_id}/stops
    PATCH  /api/admin/routes/{route_id}/stops/{stop_id}
    DELETE /api/admin/routes/{route_id}/stops/{stop_id}
    POST   /api/admin/routes/{route_id}/regenerate-tracks
    GET    /api/admin/settings
    PATCH  /api/admin/settings
    POST   /api/admin/rebuild

The ``web/`` directory is mounted at ``/`` when present, so a single Render
service can serve both the API and the dashboard. Vercel serves the same
``web/`` directory as a static site and points it at this API instead.
"""

from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from typing import Any, Optional  # noqa: E402

# `Request` must be imported even though it is only used as a type hint: with
# `from __future__ import annotations` every annotation is a lazy string, so if
# FastAPI cannot resolve the name it silently treats it as a query parameter
# (422 "Field required") instead of injecting the request object.
from fastapi import Depends, FastAPI, HTTPException, Query, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from src import admin, config, data_access, model, scheduler, security, simulator  # noqa: E402

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Log a warning at boot if the admin API is configured insecurely."""
    for warning in security.token_quality_warnings():
        logger.warning("SECURITY: %s", warning)
    yield


app = FastAPI(
    title=config.API_TITLE,
    version=config.API_VERSION,
    lifespan=lifespan,
    description=(
        "Bus GPS tracking, hourly demand forecasting and timetable optimisation. "
        "Public endpoints are read-only; /api/admin/* endpoints require a bearer "
        "token and are disabled unless ADMIN_TOKEN is set."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_credentials=False,
    # The admin API needs the write verbs. Nothing accepts cookies, so
    # allow_credentials stays False.
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _settings() -> dict:
    return config.settings()


def _service_hours(s: dict | None = None) -> list[int]:
    s = s or _settings()
    return list(range(int(s["service_start_hour"]), int(s["service_end_hour"])))


def _parse_at(value: str | None) -> datetime | None:
    """Parse the ``at`` query parameter into a naive UTC datetime.

    Accepts ISO-8601 with or without a trailing ``Z``. Bounded in length so a
    huge string cannot be handed to the parser.
    """
    if not value:
        return None
    text = value.strip()
    if len(text) > 64:
        raise HTTPException(status_code=400, detail="'at' is too long (max 64 characters).")
    if text[-1] in "Zz":
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise HTTPException(
            status_code=400, detail=f"Could not parse 'at' as an ISO-8601 timestamp: {value!r}"
        ) from None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _ensure_schedules() -> tuple:
    """Load both timetables, building them on the fly if the files are absent.

    Makes a fresh deploy self-healing: no manual pipeline step required.
    """
    original = scheduler.load_or_build_original()

    optimized = data_access.load_optimized_schedule()
    if optimized.empty:
        optimized = scheduler.build_optimized_schedule()
        if not optimized.empty:
            scheduler.save_schedule(optimized, config.OPTIMIZED_SCHEDULE)

    return original, optimized


def _run(fn, *args, **kwargs):
    """Call an admin function, turning validation errors into HTTP 400."""
    try:
        return fn(*args, **kwargs)
    except admin.AdminError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Admin operation failed: %s", fn.__name__)
        raise HTTPException(status_code=500, detail=f"{fn.__name__} failed: {exc}") from exc


# --------------------------------------------------------------------------
# Public: meta
# --------------------------------------------------------------------------
@app.get("/health", tags=["meta"])
def health() -> dict[str, Any]:
    """Liveness probe. Render hits this; it stays fast and dependency-light.

    Deliberately does not report the absolute data directory or any other
    server-side path: this endpoint is public.
    """
    return {
        "status": "ok",
        "app": config.APP_NAME,
        "version": config.API_VERSION,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "admin_enabled": security.admin_enabled(),
        "artifacts": {
            "gps_clean": config.GPS_CLEAN.exists(),
            "tickets_clean": config.TICKETS_CLEAN.exists(),
            "pred_lookup": config.PRED_LOOKUP.exists(),
            "original_schedule": config.ORIGINAL_SCHEDULE.exists(),
            "optimized_schedule": config.OPTIMIZED_SCHEDULE.exists(),
        },
        "rows": {
            "gps": len(data_access.load_gps()),
            "tickets": len(data_access.load_tickets()),
            "predictions": len(data_access.load_pred_lookup()),
        },
    }


# --------------------------------------------------------------------------
# Public: network and live state
# --------------------------------------------------------------------------
@app.get("/api/routes", tags=["network"])
def get_routes() -> dict[str, Any]:
    """Routes with their ordered stop lists."""
    routes = []
    for route_id in config.route_ids():
        routes.append(
            {
                "route_id": route_id,
                "name": config.route_name(route_id),
                "color": config.route_color(route_id),
                "stops": config.stops_for(route_id),
            }
        )
    return {"count": len(routes), "routes": routes}


@app.get("/api/state", tags=["live"])
def get_state(
    at: Optional[str] = Query(None, description="ISO-8601 timestamp to evaluate instead of now."),
    route_id: Optional[int] = Query(None, description="Restrict to one route."),
) -> dict[str, Any]:
    """Live positions of every bus in the fleet."""
    parsed = _parse_at(at)
    try:
        return simulator.live_state(at=parsed, route_id=route_id)
    except Exception as exc:  # never leak a stack trace to the client
        logger.exception("Simulation failed")
        raise HTTPException(status_code=500, detail=f"Simulation failed: {exc}") from exc


# --------------------------------------------------------------------------
# Public: demand
# --------------------------------------------------------------------------
def _demand_payload(route_id: int | None = None) -> dict[str, Any]:
    """Build the demand payload.

    Kept separate from the route handler on purpose: calling a decorated
    endpoint directly from another endpoint passes the ``Query(...)`` default
    object through as the argument value instead of ``None``.
    """
    tickets = data_access.load_tickets()
    lookup = data_access.load_pred_lookup()
    hours = _service_hours()

    route_ids = [route_id] if route_id is not None else config.route_ids()

    series = []
    for rid in route_ids:
        actuals = tickets[tickets["RouteID"] == rid] if not tickets.empty else tickets
        points = []
        for hour in hours:
            hour_rows = actuals[actuals["Timestamp"].dt.hour == hour] if not actuals.empty else actuals
            actual = float(hour_rows["TicketsSold"].mean()) if not hour_rows.empty else None
            points.append(
                {
                    "hour": hour,
                    "actual": round(actual, 2) if actual is not None else None,
                    "predicted": round(model.predict(rid, hour, lookup), 2),
                }
            )
        series.append(
            {
                "route_id": rid,
                "name": config.route_name(rid),
                "color": config.route_color(rid),
                "points": points,
            }
        )

    # Combined view across every route, which is what the headline chart shows.
    combined = []
    for hour in hours:
        actual_sum = 0.0
        actual_known = False
        predicted_sum = 0.0
        for s in series:
            point = next((p for p in s["points"] if p["hour"] == hour), None)
            if point is None:
                continue
            if point["actual"] is not None:
                actual_sum += point["actual"]
                actual_known = True
            predicted_sum += point["predicted"]
        combined.append(
            {
                "hour": hour,
                "actual": round(actual_sum, 2) if actual_known else None,
                "predicted": round(predicted_sum, 2),
            }
        )

    total_actual = sum(p["actual"] for p in combined if p["actual"] is not None)
    total_predicted = sum(p["predicted"] for p in combined)

    # Mean absolute error over the hours where we have both sides.
    paired = [(p["actual"], p["predicted"]) for p in combined if p["actual"] is not None]
    mae = round(sum(abs(a - b) for a, b in paired) / len(paired), 2) if paired else None

    return {
        "service_hours": hours,
        "combined": combined,
        "by_route": series,
        "totals": {
            "actual": round(total_actual, 2),
            "predicted": round(total_predicted, 2),
            "mae": mae,
        },
    }


@app.get("/api/demand", tags=["model"])
def get_demand(
    route_id: Optional[int] = Query(None, description="Restrict to one route."),
) -> dict[str, Any]:
    """Actual tickets sold vs the model's prediction, hour by hour.

    Note: with a single day of ticket data the "actual" and "predicted" lines
    coincide, because the model is the mean of exactly one observation per
    (route, hour). That is expected for this baseline, not a bug -- see the
    README section on the model.
    """
    return _demand_payload(route_id)


# --------------------------------------------------------------------------
# Public: schedules and KPIs
# --------------------------------------------------------------------------
@app.get("/api/schedule", tags=["schedule"])
def get_schedule(
    route_id: Optional[int] = Query(None, description="Restrict to one route."),
    limit: int = Query(200, ge=1, le=5000, description="Max stop-times to return per timetable."),
) -> dict[str, Any]:
    """Baseline vs optimised timetable, plus the KPI comparison."""
    original, optimized = _ensure_schedules()
    s = _settings()

    def slice_frame(df):
        if route_id is not None and not df.empty:
            df = df[df["route_id"] == route_id]
        total = int(len(df))
        head = df.head(limit).copy()
        if not head.empty:
            head["scheduled_time"] = head["scheduled_time"].dt.strftime("%Y-%m-%d %H:%M:%S")
        return {"total": total, "returned": int(len(head)), "rows": head.to_dict(orient="records")}

    return {
        "original": slice_frame(original),
        "optimized": slice_frame(optimized),
        "comparison": scheduler.compare_schedules(original, optimized),
        "parameters": {
            "base_headway_min": s["base_headway_min"],
            "min_headway_min": s["min_headway_min"],
            "max_headway_min": s["max_headway_min"],
            "bus_capacity": s["bus_capacity"],
        },
    }


@app.get("/api/kpis", tags=["meta"])
def get_kpis() -> dict[str, Any]:
    """Headline numbers for the dashboard header."""
    original, optimized = _ensure_schedules()
    comparison = scheduler.compare_schedules(original, optimized)
    state = simulator.live_state()
    demand = _demand_payload()
    buses = state.get("buses", [])
    count = state.get("count", 0)

    gps = data_access.load_gps()
    return {
        "fleet": {
            "buses": int(gps["BusID"].nunique()) if not gps.empty else 0,
            "routes": len(config.route_ids()),
            "stops": int(sum(len(config.stops_for(r)) for r in config.route_ids())),
            "gps_samples": int(len(gps)),
        },
        "schedules": comparison,
        "demand": demand["totals"],
        "live": {
            "simulated_time": state.get("simulated_time"),
            "buses_tracked": count,
            "avg_speed": round(sum(b["Speed"] for b in buses) / max(count, 1), 1),
            "avg_occupancy_pct": round(sum(b["OccupancyPct"] for b in buses) / max(count, 1), 1),
        },
    }


# --------------------------------------------------------------------------
# Admin: status and network
# --------------------------------------------------------------------------
@app.post("/api/admin/login", tags=["admin"])
def admin_login(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    """Exchange the console password for a short-lived session token.

    The password is checked server side against a salted PBKDF2 hash. It is
    never compared in the browser: the dashboard is a static file, so any
    client-side check could be read straight out of "view source".
    """
    if not security.admin_enabled():
        raise HTTPException(
            status_code=503,
            detail="Admin API is disabled. Set ADMIN_PASSWORD or ADMIN_TOKEN.",
        )

    key = security._client_key(request)
    if security._is_locked_out(key):
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Try again in a few minutes.",
            headers={"Retry-After": "300"},
        )

    password = payload.get("password") if isinstance(payload, dict) else None
    if not password or not isinstance(password, str):
        raise HTTPException(status_code=400, detail="password is required.")

    if len(password) > 256:
        raise HTTPException(status_code=400, detail="password is too long.")

    if not security.verify_password(password):
        security._note_failure(key)
        raise HTTPException(status_code=401, detail="Incorrect password.")

    security._note_success(key)
    session = security.issue_session_token()
    session["using_default_password"] = security.using_default_password()
    return session


@app.post("/api/admin/change-password", tags=["admin"])
def admin_change_password(
    payload: dict[str, Any],
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Change the console password. Body: ``{"current_password", "new_password"}``."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object.")
    current = payload.get("current_password")
    new = payload.get("new_password")
    if not current or not new:
        raise HTTPException(
            status_code=400, detail="current_password and new_password are required."
        )
    try:
        return security.change_password(current, new)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/admin/status", tags=["admin"])
def admin_status(
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Is the admin API enabled, and how big is the current network?"""
    return _run(admin.get_status)


@app.get("/api/admin/network", tags=["admin"])
def admin_network(
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Full route/stop/bus detail for the admin editor."""
    return _run(admin.get_network)


# --------------------------------------------------------------------------
# Admin: buses
# --------------------------------------------------------------------------
@app.post("/api/admin/buses", tags=["admin"])
def admin_add_bus(
    payload: dict[str, Any],
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Add a bus to a route. Body: ``{"bus_id": "R3B1", "route_id": 3}``."""
    bus_id = payload.get("bus_id") if isinstance(payload, dict) else None
    route_id = payload.get("route_id") if isinstance(payload, dict) else None
    if not bus_id or route_id is None:
        raise HTTPException(status_code=400, detail="bus_id and route_id are required.")
    return _run(admin.add_bus, bus_id, route_id)


@app.patch("/api/admin/buses/{bus_id}", tags=["admin"])
def admin_update_bus(
    bus_id: str,
    payload: dict[str, Any],
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Move a bus to another route. Body: ``{"route_id": 2}``."""
    route_id = payload.get("route_id") if isinstance(payload, dict) else None
    return _run(admin.update_bus, bus_id, route_id)


@app.delete("/api/admin/buses/{bus_id}", tags=["admin"])
def admin_remove_bus(
    bus_id: str,
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Delete a bus and its GPS history."""
    return _run(admin.remove_bus, bus_id)


# --------------------------------------------------------------------------
# Admin: routes
# --------------------------------------------------------------------------
@app.post("/api/admin/routes", tags=["admin"])
def admin_add_route(
    payload: dict[str, Any],
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Create a route. Body: ``{"name": "R3 ...", "color": "#16a34a"}``."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object.")
    if not payload.get("name") or not payload.get("color"):
        raise HTTPException(status_code=400, detail="name and color are required.")
    return _run(admin.add_route, payload["name"], payload["color"], payload.get("route_id"))


@app.patch("/api/admin/routes/{route_id}", tags=["admin"])
def admin_update_route(
    route_id: int,
    payload: dict[str, Any],
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Rename or recolour a route. Body: ``{"name": ..., "color": ...}``."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object.")
    return _run(admin.update_route, route_id, payload.get("name"), payload.get("color"))


@app.delete("/api/admin/routes/{route_id}", tags=["admin"])
def admin_remove_route(
    route_id: int,
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Delete a route, its buses and its ticket history."""
    return _run(admin.remove_route, route_id)


# --------------------------------------------------------------------------
# Admin: stops
# --------------------------------------------------------------------------
@app.post("/api/admin/routes/{route_id}/stops", tags=["admin"])
def admin_add_stop(
    route_id: int,
    payload: dict[str, Any],
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Append a stop. Body: ``{"stop_name": "...", "lat": 12.9, "lon": 77.6}``."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object.")
    return _run(
        admin.add_stop,
        route_id,
        payload.get("stop_name") or "New stop",
        payload.get("lat"),
        payload.get("lon"),
        payload.get("stop_id"),
        payload.get("position"),
    )


@app.put("/api/admin/routes/{route_id}/stops", tags=["admin"])
def admin_set_stops(
    route_id: int,
    payload: dict[str, Any],
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Replace the whole path. Body: ``{"stops": [{...}, ...]}``."""
    stops = payload.get("stops") if isinstance(payload, dict) else None
    if not isinstance(stops, list):
        raise HTTPException(status_code=400, detail='Body must be {"stops": [...]}.')
    return _run(admin.set_stops, route_id, stops)


@app.patch("/api/admin/routes/{route_id}/stops/{stop_id}", tags=["admin"])
def admin_update_stop(
    route_id: int,
    stop_id: str,
    payload: dict[str, Any],
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Edit one stop's name, coordinates or position in the path."""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object.")
    allowed = {"stop_name", "lat", "lon", "position"}
    unknown = set(payload) - allowed
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown field(s): {sorted(unknown)}")
    return _run(
        admin.update_stop,
        route_id,
        stop_id,
        stop_name=payload.get("stop_name"),
        lat=payload.get("lat"),
        lon=payload.get("lon"),
        position=payload.get("position"),
    )


@app.delete("/api/admin/routes/{route_id}/stops/{stop_id}", tags=["admin"])
def admin_remove_stop(
    route_id: int,
    stop_id: str,
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Remove a stop from a route."""
    return _run(admin.remove_stop, route_id, stop_id)


@app.post("/api/admin/routes/{route_id}/regenerate-tracks", tags=["admin"])
def admin_regenerate_tracks(
    route_id: int,
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Re-synthesise bus tracks so they follow the route's current path."""
    return _run(admin.regenerate_tracks, route_id)


# --------------------------------------------------------------------------
# Admin: settings and rebuild
# --------------------------------------------------------------------------
@app.get("/api/admin/settings", tags=["admin"])
def admin_get_settings(
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Current scheduling settings and the allowed range for each."""
    return _run(admin.get_settings)


@app.patch("/api/admin/settings", tags=["admin"])
def admin_update_settings(
    payload: dict[str, Any],
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Change scheduling settings, e.g. ``{"base_headway_min": 20}``."""
    if not isinstance(payload, dict) or not payload:
        raise HTTPException(status_code=400, detail="Body must be a non-empty JSON object.")
    return _run(admin.update_settings, payload)


@app.post("/api/admin/rebuild", tags=["admin"])
def admin_rebuild(
    _: None = Depends(security.require_admin),
) -> dict[str, Any]:
    """Recompute the demand model and both timetables from current raw data."""
    return _run(admin.rebuild)


# --------------------------------------------------------------------------
# Static dashboard
# --------------------------------------------------------------------------
# Registered last so it never shadows /health, /api/* or /docs.
if config.WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(config.WEB_DIR), html=True), name="web")


def main() -> None:
    import os

    import uvicorn

    uvicorn.run(
        "src.api:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=os.getenv("RELOAD", "false").lower() == "true",
    )


if __name__ == "__main__":
    main()
