"""Admin operations: mutate the network, the fleet and the timetable.

This module is the only place that writes to the data files, which keeps every
rule in one place. It never touches HTTP -- :mod:`src.api` handles auth and
status codes, then calls these functions.

Everything here is defensive on purpose: an admin endpoint is reachable from
the public internet, so every value is validated against an allowlist pattern
or a numeric range before it gets near a file.

What "synthetic" means
    Buses created by ``src/generate_data.py`` or by :func:`add_bus` have a GPS
    track generated from the route's stop list. Those tracks are safe to
    regenerate (that is how "change path" moves the buses). A bus marked
    ``synthetic: false`` is assumed to carry real GPS history and is never
    overwritten -- only reassigned or deleted.
"""

from __future__ import annotations

import hashlib
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src import clean_data, config, data_access, model, scheduler, store  # noqa: E402


class AdminError(ValueError):
    """Raised for bad admin input. The API turns this into HTTP 400."""


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------
# Deliberately strict: these values end up in JSON files and in rendered HTML.
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
# Printable text without markup characters or control codes.
NAME_RE = re.compile(r"^[^\x00-\x1f<>&\"'`\\]{1,80}$")

MAX_ROUTES = 50
MAX_STOPS_PER_ROUTE = 100
MAX_BUSES = 300

SETTING_RANGES: dict[str, tuple[float, float]] = {
    "service_start_hour": (0, 23),
    "service_end_hour": (1, 24),
    "base_headway_min": (1, 180),
    "min_headway_min": (1, 180),
    "max_headway_min": (1, 240),
    "stop_travel_min": (0, 60),
    "bus_capacity": (1, 500),
    "sim_speed": (0, 1000),
}


def _require_id(value, label: str) -> str:
    text = str(value or "").strip()
    if not ID_RE.match(text):
        raise AdminError(
            f"{label} must be 1-32 characters of A-Z, a-z, 0-9, underscore or hyphen, "
            f"and must start with a letter or digit. Got {text!r}."
        )
    return text


def _require_name(value, label: str) -> str:
    text = str(value or "").strip()
    if not NAME_RE.match(text):
        raise AdminError(
            f"{label} must be 1-80 characters and must not contain < > & \" ' ` \\ or control characters."
        )
    return text


def _require_color(value) -> str:
    text = str(value or "").strip()
    if not COLOR_RE.match(text):
        raise AdminError(f"color must look like #1a2b3c. Got {text!r}.")
    return text


def _require_number(value, label: str, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise AdminError(f"{label} must be a number. Got {value!r}.") from None
    if not np.isfinite(number):
        raise AdminError(f"{label} must be a finite number.")
    if not (low <= number <= high):
        raise AdminError(f"{label} must be between {low} and {high}. Got {number}.")
    return number


def _require_lat_lon(lat, lon) -> tuple[float, float]:
    # Not restricted to the India bounding box: the network may legitimately
    # live anywhere. We only reject values that are not valid coordinates.
    lat = _require_number(lat, "lat", -90, 90)
    lon = _require_number(lon, "lon", -180, 180)
    return float(lat), float(lon)


# --------------------------------------------------------------------------
# Reads
# --------------------------------------------------------------------------
def get_network() -> dict:
    """Routes (with stops) and the bus roster, plus which buses have GPS data."""
    gps = data_access.load_gps()
    with_tracks = set(gps["BusID"].dropna().astype(str)) if not gps.empty else set()

    buses = []
    for bus in config.buses():
        bus_id = str(bus["bus_id"])
        buses.append(
            {
                "bus_id": bus_id,
                "route_id": int(bus["route_id"]),
                "synthetic": bool(bus.get("synthetic", False)),
                "has_track": bus_id in with_tracks,
            }
        )
    return {"routes": config.routes(), "buses": buses}


def get_settings() -> dict:
    """Current settings plus the allowed range for each one."""
    current = config.settings()
    return {
        "settings": current,
        "ranges": {k: {"min": v[0], "max": v[1]} for k, v in SETTING_RANGES.items()},
    }


def get_status() -> dict:
    """Is admin enabled, and how big is the current network?"""
    from src import security

    return {
        "enabled": security.admin_enabled(),
        "warnings": security.token_quality_warnings(),
        "using_default_password": security.using_default_password(),
        "admin_enabled": security.admin_enabled(),  # kept for older clients
        "routes": len(config.routes()),
        "stops": sum(len(r.get("stops", [])) for r in config.routes()),
        "buses": len(config.buses()),
        "limits": {
            "max_routes": MAX_ROUTES,
            "max_stops_per_route": MAX_STOPS_PER_ROUTE,
            "max_buses": MAX_BUSES,
        },
    }


# --------------------------------------------------------------------------
# GPS helpers
# --------------------------------------------------------------------------
def _load_raw_gps() -> pd.DataFrame:
    if not config.GPS_RAW.exists():
        return pd.DataFrame(
            columns=["BusID", "RouteID", "Timestamp", "Latitude", "Longitude", "Speed"]
        )
    df = pd.read_csv(config.GPS_RAW, parse_dates=["Timestamp"])
    return df


def _gps_window(df: pd.DataFrame) -> tuple[datetime, datetime, int]:
    """(start, end, step_minutes) inferred from the existing log."""
    if df.empty:
        start = datetime(2025, 9, 13, 8, 0, 0)
        return start, start + timedelta(minutes=175), 5

    start = df["Timestamp"].min().to_pydatetime()
    end = df["Timestamp"].max().to_pydatetime()
    diffs = df.sort_values(["BusID", "Timestamp"]).groupby("BusID")["Timestamp"].diff()
    step = int(diffs.dt.total_seconds().median() // 60) if diffs.notna().any() else 5
    # Written as an explicit guard rather than a conditional expression: the
    # old one-liner parsed as `(start, end, (max(step,1) if step else (start,
    # end, 5)))`, so a median interval of 0 minutes returned a *tuple* as the
    # step and blew up the arithmetic in synthesize_track().
    if not step:
        return start, end, 5
    return start, end, max(step, 1)


def synthesize_track(bus_id: str, route_id: int, stops: list[dict]) -> pd.DataFrame:
    """Fabricate a GPS track that walks a bus along its route and back.

    Deterministic for a given bus id, so rebuilding does not make buses jump.
    """
    if len(stops) < 2:
        raise AdminError(
            f"Route {route_id} needs at least 2 stops before a bus can be added to it."
        )

    raw = _load_raw_gps()
    start, end, step = _gps_window(raw)
    n = max(int((end - start).total_seconds() // (step * 60)) + 1, 2)

    lats = np.array([float(s["lat"]) for s in stops], dtype=float)
    lons = np.array([float(s["lon"]) for s in stops], dtype=float)

    # Arc length along the stop polyline.
    seg = np.hypot(np.diff(lats), np.diff(lons))
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1])
    if total <= 0:
        raise AdminError(f"Route {route_id}'s stops are all at the same point.")

    # Triangle wave: out to the end of the route, then back.
    u = np.linspace(0.0, 1.0, n)
    target = (1.0 - np.abs(2.0 * u - 1.0)) * total

    lat = np.interp(target, cum, lats)
    lon = np.interp(target, cum, lons)

    # Small deterministic jitter so buses are not exactly on the centre line.
    seed = int(hashlib.sha256(bus_id.encode("utf-8")).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)
    lat = lat + rng.normal(0.0, 0.00012, n)
    lon = lon + rng.normal(0.0, 0.00012, n)

    # Derive speed from actual displacement so it stays consistent with the path.
    km_per_deg = 111.32
    d_lat_km = np.diff(lat) * km_per_deg
    d_lon_km = np.diff(lon) * km_per_deg * np.cos(np.radians(lat[:-1]))
    kph = np.hypot(d_lat_km, d_lon_km) / (step / 60.0)
    speed = np.concatenate([kph, [kph[-1]]]) if len(kph) else np.full(n, 25.0)
    speed = np.clip(speed, 5.0, 60.0)

    return pd.DataFrame(
        {
            "BusID": [bus_id] * n,
            "RouteID": [int(route_id)] * n,
            "Timestamp": [start + timedelta(minutes=step * i) for i in range(n)],
            "Latitude": np.round(lat, 8),
            "Longitude": np.round(lon, 8),
            "Speed": np.round(speed, 1),
        }
    )


def _commit_gps(raw: pd.DataFrame) -> None:
    """Persist the raw log, re-clean it, and drop every read cache."""
    raw = raw.sort_values(["BusID", "Timestamp"]).reset_index(drop=True)
    store.write_csv(raw, config.GPS_RAW)

    cleaned = clean_data.clean_gps(raw)
    store.write_csv(cleaned, config.GPS_CLEAN)
    data_access.invalidate_cache()


def _commit_tickets(df: pd.DataFrame) -> None:
    df = df.sort_values(["RouteID", "Timestamp"]).reset_index(drop=True)
    store.write_csv(df, config.TICKETS_RAW)
    cleaned = clean_data.clean_tickets(df)
    store.write_csv(cleaned, config.TICKETS_CLEAN)
    data_access.invalidate_cache()


# --------------------------------------------------------------------------
# Buses
# --------------------------------------------------------------------------
def add_bus(bus_id: str, route_id: int) -> dict:
    """Add a bus to a route and give it a synthetic track along that route."""
    bus_id = _require_id(bus_id, "bus_id")

    routes = config.routes()
    route = next((r for r in routes if int(r["route_id"]) == int(route_id)), None)
    if route is None:
        raise AdminError(f"Route {route_id} does not exist.")

    buses = config.buses()
    if any(str(b["bus_id"]) == bus_id for b in buses):
        raise AdminError(f"Bus {bus_id} already exists.")
    if len(buses) >= MAX_BUSES:
        raise AdminError(f"Refusing to exceed {MAX_BUSES} buses.")

    track = synthesize_track(bus_id, int(route_id), route.get("stops", []))

    raw = _load_raw_gps()
    raw = raw[raw["BusID"].astype(str) != bus_id]
    _commit_gps(pd.concat([raw, track], ignore_index=True))

    buses.append({"bus_id": bus_id, "route_id": int(route_id), "synthetic": True})
    store.save_buses(buses)

    return {"bus_id": bus_id, "route_id": int(route_id), "samples": len(track)}


def update_bus(bus_id: str, route_id: int | None = None) -> dict:
    """Move a bus to another route, regenerating its track if it is synthetic."""
    bus_id = _require_id(bus_id, "bus_id")

    buses = config.buses()
    bus = next((b for b in buses if str(b["bus_id"]) == bus_id), None)
    if bus is None:
        raise AdminError(f"Bus {bus_id} does not exist.")

    if route_id is None:
        return {"bus_id": bus_id, "changed": False}

    routes = config.routes()
    route = next((r for r in routes if int(r["route_id"]) == int(route_id)), None)
    if route is None:
        raise AdminError(f"Route {route_id} does not exist.")

    bus["route_id"] = int(route_id)
    regenerated = False

    if bus.get("synthetic", False):
        raw = _load_raw_gps()
        track = synthesize_track(bus_id, int(route_id), route.get("stops", []))
        raw = raw[raw["BusID"].astype(str) != bus_id]
        _commit_gps(pd.concat([raw, track], ignore_index=True))
        regenerated = True
    else:
        # Real GPS history is never overwritten; just relabel the route.
        raw = _load_raw_gps()
        mask = raw["BusID"].astype(str) == bus_id
        raw.loc[mask, "RouteID"] = int(route_id)
        _commit_gps(raw)

    store.save_buses(buses)
    return {"bus_id": bus_id, "route_id": int(route_id), "track_regenerated": regenerated}


def remove_bus(bus_id: str) -> dict:
    """Delete a bus and every GPS sample belonging to it."""
    bus_id = _require_id(bus_id, "bus_id")

    buses = config.buses()
    remaining = [b for b in buses if str(b["bus_id"]) != bus_id]
    if len(remaining) == len(buses):
        raise AdminError(f"Bus {bus_id} does not exist.")

    raw = _load_raw_gps()
    removed_rows = int((raw["BusID"].astype(str) == bus_id).sum())
    _commit_gps(raw[raw["BusID"].astype(str) != bus_id])

    store.save_buses(remaining)
    return {"bus_id": bus_id, "removed_samples": removed_rows}


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
def add_route(name: str, color: str, route_id: int | None = None) -> dict:
    """Create an empty route. Add stops to it before adding buses."""
    name = _require_name(name, "name")
    color = _require_color(color)

    routes = config.routes()
    if len(routes) >= MAX_ROUTES:
        raise AdminError(f"Refusing to exceed {MAX_ROUTES} routes.")

    if route_id is None:
        used = {int(r["route_id"]) for r in routes}
        route_id = next(i for i in range(1, MAX_ROUTES + 1) if i not in used)
    route_id = int(route_id)
    if any(int(r["route_id"]) == route_id for r in routes):
        raise AdminError(f"Route {route_id} already exists.")

    route = {"route_id": route_id, "name": name, "color": color, "stops": []}
    routes.append(route)
    store.save_routes(routes)
    return route


def update_route(route_id: int, name: str | None = None, color: str | None = None) -> dict:
    """Rename or recolour a route."""
    routes = config.routes()
    route = next((r for r in routes if int(r["route_id"]) == int(route_id)), None)
    if route is None:
        raise AdminError(f"Route {route_id} does not exist.")

    if name is not None:
        route["name"] = _require_name(name, "name")
    if color is not None:
        route["color"] = _require_color(color)

    store.save_routes(routes)
    return route


def remove_route(route_id: int) -> dict:
    """Delete a route, its buses, its ticket history and its schedule rows."""
    route_id = int(route_id)
    routes = config.routes()
    remaining = [r for r in routes if int(r["route_id"]) != route_id]
    if len(remaining) == len(routes):
        raise AdminError(f"Route {route_id} does not exist.")

    removed_bus_ids = [
        str(b["bus_id"]) for b in config.buses() if int(b["route_id"]) == route_id
    ]
    store.save_buses(
        [b for b in config.buses() if int(b["route_id"]) != route_id]
    )
    store.save_routes(remaining)

    raw = _load_raw_gps()
    removed_samples = int(raw["BusID"].astype(str).isin(removed_bus_ids).sum())
    _commit_gps(raw[~raw["BusID"].astype(str).isin(removed_bus_ids)])

    tickets = pd.read_csv(config.TICKETS_RAW, parse_dates=["Timestamp"]) \
        if config.TICKETS_RAW.exists() else pd.DataFrame()
    if not tickets.empty:
        _commit_tickets(tickets[tickets["RouteID"].astype(int) != route_id])

    return {
        "route_id": route_id,
        "removed_buses": removed_bus_ids,
        "removed_samples": removed_samples,
        "needs_rebuild": True,
    }


# --------------------------------------------------------------------------
# Stops (the route path)
# --------------------------------------------------------------------------
def _make_stop_id(route_id: int, existing: list[dict]) -> str:
    used = {str(s["stop_id"]) for s in existing}
    for i in range(1, MAX_STOPS_PER_ROUTE + 1):
        candidate = f"R{route_id}S{i}"
        if candidate not in used:
            return candidate
    raise AdminError(f"Route {route_id} has no free stop ids left.")


def _find_route(route_id: int) -> dict:
    route = next((r for r in config.routes() if int(r["route_id"]) == int(route_id)), None)
    if route is None:
        raise AdminError(f"Route {route_id} does not exist.")
    return route


def add_stop(route_id: int, stop_name: str, lat: float, lon: float,
             stop_id: str | None = None, position: int | None = None) -> dict:
    """Append a stop to a route (or insert it at ``position``)."""
    routes = config.routes()
    route = _find_route(route_id)
    stops = list(route.get("stops", []))

    if len(stops) >= MAX_STOPS_PER_ROUTE:
        raise AdminError(f"Refusing to exceed {MAX_STOPS_PER_ROUTE} stops on one route.")

    stop_id = _require_id(stop_id, "stop_id") if stop_id else _make_stop_id(route_id, stops)
    if any(str(s["stop_id"]) == stop_id for s in stops):
        raise AdminError(f"Stop {stop_id} already exists on route {route_id}.")

    lat, lon = _require_lat_lon(lat, lon)
    stop = {
        "stop_id": stop_id,
        "stop_name": _require_name(stop_name, "stop_name"),
        "lat": lat,
        "lon": lon,
    }

    if position is None:
        stops.append(stop)
    else:
        position = int(_require_number(position, "position", 0, len(stops)))
        stops.insert(position, stop)

    route["stops"] = stops
    store.save_routes(routes)
    return stop


def update_stop(route_id: int, stop_id: str, **fields) -> dict:
    """Edit name, coordinates or order of one stop."""
    routes = config.routes()
    route = _find_route(route_id)
    stops = list(route.get("stops", []))
    stop_id = _require_id(stop_id, "stop_id")

    stop = next((s for s in stops if str(s["stop_id"]) == stop_id), None)
    if stop is None:
        raise AdminError(f"Stop {stop_id} does not exist on route {route_id}.")

    if "stop_name" in fields and fields["stop_name"] is not None:
        stop["stop_name"] = _require_name(fields["stop_name"], "stop_name")
    if "lat" in fields and fields["lat"] is not None:
        stop["lat"], stop["lon"] = _require_lat_lon(
            fields["lat"], fields.get("lon", stop["lon"])
        )
    if "lon" in fields and fields["lon"] is not None and "lat" not in fields:
        stop["lat"], stop["lon"] = _require_lat_lon(stop["lat"], fields["lon"])
    if "position" in fields and fields["position"] is not None:
        position = int(_require_number(fields["position"], "position", 0, len(stops) - 1))
        stops.remove(stop)
        stops.insert(position, stop)

    route["stops"] = stops
    store.save_routes(routes)
    return stop


def remove_stop(route_id: int, stop_id: str) -> dict:
    """Remove a stop from a route's path."""
    routes = config.routes()
    route = _find_route(route_id)
    stops = list(route.get("stops", []))
    stop_id = _require_id(stop_id, "stop_id")

    remaining = [s for s in stops if str(s["stop_id"]) != stop_id]
    if len(remaining) == len(stops):
        raise AdminError(f"Stop {stop_id} does not exist on route {route_id}.")

    route["stops"] = remaining
    store.save_routes(routes)
    return {"route_id": int(route_id), "stop_id": stop_id, "remaining_stops": len(remaining)}


def set_stops(route_id: int, stops: list[dict]) -> dict:
    """Replace a route's entire path in one shot.

    Preferred over repeated add/remove when the admin UI reorders stops: one
    write, one cache invalidation, no intermediate invalid states.
    """
    if not isinstance(stops, list) or not stops:
        raise AdminError("stops must be a non-empty list.")
    if len(stops) > MAX_STOPS_PER_ROUTE:
        raise AdminError(f"Refusing to exceed {MAX_STOPS_PER_ROUTE} stops on one route.")

    cleaned, seen = [], set()
    for raw_stop in stops:
        if not isinstance(raw_stop, dict):
            raise AdminError("Each stop must be an object.")
        stop_id = _require_id(raw_stop.get("stop_id"), "stop_id")
        if stop_id in seen:
            raise AdminError(f"Duplicate stop_id {stop_id}.")
        seen.add(stop_id)
        lat, lon = _require_lat_lon(raw_stop.get("lat"), raw_stop.get("lon"))
        cleaned.append(
            {
                "stop_id": stop_id,
                "stop_name": _require_name(raw_stop.get("stop_name"), "stop_name"),
                "lat": lat,
                "lon": lon,
            }
        )

    routes = config.routes()
    route = _find_route(route_id)
    route["stops"] = cleaned
    store.save_routes(routes)
    return {"route_id": int(route_id), "stops": cleaned}


def regenerate_tracks(route_id: int) -> dict:
    """Re-synthesise the tracks of every synthetic bus on a route.

    Call this after changing a route's path so buses follow the new road
    instead of the old one.
    """
    route = _find_route(route_id)
    stops = route.get("stops", [])
    if len(stops) < 2:
        raise AdminError("The route needs at least 2 stops before tracks can be generated.")

    buses = [b for b in config.buses()
             if int(b["route_id"]) == int(route_id) and b.get("synthetic", False)]
    if not buses:
        return {"route_id": int(route_id), "regenerated": 0}

    raw = _load_raw_gps()
    for bus in buses:
        bus_id = str(bus["bus_id"])
        track = synthesize_track(bus_id, int(route_id), stops)
        raw = raw[raw["BusID"].astype(str) != bus_id]
        raw = pd.concat([raw, track], ignore_index=True)

    _commit_gps(raw)
    return {
        "route_id": int(route_id),
        "regenerated": len(buses),
        "buses": [str(b["bus_id"]) for b in buses],
    }


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
def update_settings(patch: dict) -> dict:
    """Validate and persist operator settings."""
    if not isinstance(patch, dict) or not patch:
        raise AdminError("Provide an object of settings to update.")

    validated: dict[str, float] = {}
    for key, value in patch.items():
        if key not in SETTING_RANGES:
            raise AdminError(f"Unknown setting {key!r}.")
        low, high = SETTING_RANGES[key]
        validated[key] = _require_number(value, key, low, high)

    # Cross-field rules the per-field ranges cannot express.
    start = validated.get("service_start_hour", config.setting("service_start_hour"))
    end = validated.get("service_end_hour", config.setting("service_end_hour"))
    if end <= start:
        raise AdminError("service_end_hour must be greater than service_start_hour.")

    lo = validated.get("min_headway_min", config.setting("min_headway_min"))
    hi = validated.get("max_headway_min", config.setting("max_headway_min"))
    if lo > hi:
        raise AdminError("min_headway_min must not exceed max_headway_min.")

    return {"settings": store.save_settings(validated)}


# --------------------------------------------------------------------------
# Rebuild
# --------------------------------------------------------------------------
def rebuild() -> dict:
    """Recompute every derived artifact from the current raw data.

    Run this after editing routes, stops or settings so the timetables and the
    demand model reflect them.
    """
    _commit_gps(_load_raw_gps())

    lookup = model.save_lookup()

    original = scheduler.build_baseline_schedule()
    scheduler.save_schedule(original, config.ORIGINAL_SCHEDULE)

    optimized = scheduler.build_optimized_schedule()
    scheduler.save_schedule(optimized, config.OPTIMIZED_SCHEDULE)

    data_access.invalidate_cache()
    store.invalidate_cache()

    return {
        "predictions": int(len(lookup)),
        "original_stop_times": int(len(original)),
        "optimized_stop_times": int(len(optimized)),
        "comparison": scheduler.compare_schedules(original, optimized),
    }
