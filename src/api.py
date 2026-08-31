"""HTTP API for the Smart Bus Optimization project.

This is the service that gets deployed to Render. It is a thin, read-only
layer over the same modules the CLI and the Streamlit dashboard use, so there
is exactly one implementation of "where is bus R1B2" and one implementation of
"what is the optimised timetable".

Endpoints
    GET /health           liveness + whether the data pipeline has been run
    GET /api/routes       network definition (routes and stops)
    GET /api/state        live fleet positions (computed on request)
    GET /api/demand       actual vs predicted tickets, per route per hour
    GET /api/schedule     baseline and optimised timetables + KPI comparison
    GET /api/kpis         headline numbers for the dashboard header
    GET /docs             interactive OpenAPI docs

The ``web/`` directory is mounted at ``/`` when present, so a single Render
service can serve both the API and the dashboard. Vercel serves the same
``web/`` directory as a static site and points it at this API instead.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from typing import Any, Optional  # noqa: E402

from fastapi import FastAPI, HTTPException, Query  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from src import config, data_access, model, scheduler, simulator  # noqa: E402

app = FastAPI(
    title=config.API_TITLE,
    version=config.API_VERSION,
    description=(
        "Read-only API over the bus GPS log, the hourly demand model and the "
        "optimised timetable. Every response is derived on demand; nothing is "
        "stored between requests."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)


def _service_hours() -> list[int]:
    return list(range(config.SERVICE_START_HOUR, config.SERVICE_END_HOUR))


def _ensure_schedules() -> tuple:
    """Load both timetables, building them on the fly if the files are absent.

    Makes a fresh deploy self-healing: no manual pipeline step required.
    """
    original = scheduler.load_or_build_original()

    optimized = data_access.load_optimized_schedule()
    if optimized.empty:
        optimized = scheduler.build_optimized_schedule()
        if not optimized.empty:
            optimized.to_csv(config.OPTIMIZED_SCHEDULE, index=False)
            data_access.invalidate_cache()

    return original, optimized


@app.get("/health", tags=["meta"])
def health() -> dict[str, Any]:
    """Liveness probe. Render hits this; it must stay fast and dependency-light."""
    return {
        "status": "ok",
        "app": config.APP_NAME,
        "version": config.API_VERSION,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "data_dir": str(config.DATA_DIR),
        "sim_speed": config.SIM_SPEED,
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
    if at:
        try:
            datetime.fromisoformat(at.replace("Z", "+00:00").replace("+00:00", ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Could not parse 'at': {exc}") from exc

    try:
        return simulator.live_state(at=at, route_id=route_id)
    except Exception as exc:  # never leak a stack trace to the client
        raise HTTPException(status_code=500, detail=f"Simulation failed: {exc}") from exc


def _demand_payload(route_id: int | None = None) -> dict[str, Any]:
    """Build the demand payload.

    Kept separate from the route handler on purpose: calling a decorated
    endpoint directly from another endpoint passes the ``Query(...)`` default
    object through as the argument value instead of ``None``.
    """
    tickets = data_access.load_tickets()
    lookup = data_access.load_pred_lookup()

    route_ids = [route_id] if route_id is not None else config.route_ids()

    series = []
    for rid in route_ids:
        actuals = tickets[tickets["RouteID"] == rid] if not tickets.empty else tickets
        points = []
        for hour in _service_hours():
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
    for hour in _service_hours():
        actual_sum = 0.0
        actual_known = False
        predicted_sum = 0.0
        for s in series:
            point = next(p for p in s["points"] if p["hour"] == hour)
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
        "service_hours": _service_hours(),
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


@app.get("/api/schedule", tags=["schedule"])
def get_schedule(
    route_id: Optional[int] = Query(None, description="Restrict to one route."),
    limit: int = Query(200, ge=1, le=5000, description="Max stop-times to return per timetable."),
) -> dict[str, Any]:
    """Baseline vs optimised timetable, plus the KPI comparison."""
    original, optimized = _ensure_schedules()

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
            "base_headway_min": config.BASE_HEADWAY_MIN,
            "min_headway_min": config.MIN_HEADWAY_MIN,
            "max_headway_min": config.MAX_HEADWAY_MIN,
            "bus_capacity": config.BUS_CAPACITY,
        },
    }


@app.get("/api/kpis", tags=["meta"])
def get_kpis() -> dict[str, Any]:
    """Headline numbers for the dashboard header."""
    original, optimized = _ensure_schedules()
    comparison = scheduler.compare_schedules(original, optimized)
    state = simulator.live_state()
    demand = _demand_payload()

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
            "buses_tracked": state.get("count", 0),
            "avg_speed": round(
                sum(b["Speed"] for b in state.get("buses", [])) / max(state.get("count", 0), 1), 1
            ),
            "avg_occupancy_pct": round(
                sum(b["OccupancyPct"] for b in state.get("buses", [])) / max(state.get("count", 0), 1), 1
            ),
        },
    }


# Serve the static dashboard alongside the API when the directory is present.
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
