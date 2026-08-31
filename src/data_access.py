"""Cached, fault-tolerant readers for every CSV the project produces.

All loaders return a DataFrame with a *known* schema and never raise when a
file is missing or half-written -- they return an empty frame with the right
columns instead. That is what lets the API and the dashboard boot on a fresh
Render deploy before the pipeline has been run.

The cache is keyed on file mtime, so re-running ``src/model.py`` or
``src/scheduler.py`` is picked up within a second without restarting the
server.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from typing import Dict, Tuple  # noqa: E402

import pandas as pd  # noqa: E402

from src import config  # noqa: E402

# --------------------------------------------------------------------------
# Canonical schemas (column -> dtype), used to build empty frames.
# --------------------------------------------------------------------------
GPS_COLUMNS = ["BusID", "RouteID", "Timestamp", "Latitude", "Longitude", "Speed"]
TICKET_COLUMNS = ["RouteID", "Timestamp", "TicketsSold"]
LOOKUP_COLUMNS = ["RouteID", "Hour", "Predicted"]
SCHEDULE_COLUMNS = [
    "route_id",
    "trip_id",
    "stop_id",
    "stop_name",
    "scheduled_time",
    "headway_min",
    "predicted_demand",
]

_CACHE: Dict[str, Tuple[float, pd.DataFrame]] = {}


def invalidate_cache() -> None:
    """Drop every cached frame (call after regenerating data in-process)."""
    _CACHE.clear()


def _empty(columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype="object") for c in columns})


def _read_csv(path: Path, **kwargs) -> pd.DataFrame:
    path = Path(path)
    if not path.exists():
        return pd.DataFrame()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return pd.DataFrame()

    # Key on (mtime, size) rather than mtime alone: a rewrite inside the same
    # mtime tick (fast SSDs, coarse timestamps) would otherwise serve stale data.
    try:
        size = path.stat().st_size
    except OSError:
        size = 0

    key = f"{path.resolve()}::{mtime}:{size}::{repr(sorted(kwargs.items()))}"
    hit = _CACHE.get(key)
    if hit is not None:
        return hit[1].copy()

    try:
        df = pd.read_csv(path, **kwargs)
    except Exception:
        # Truncated / corrupt file: behave as if it were absent.
        return pd.DataFrame()

    _CACHE[key] = (mtime, df)
    return df.copy()


# --------------------------------------------------------------------------
# GPS
# --------------------------------------------------------------------------
def load_gps(clean: bool = True) -> pd.DataFrame:
    """Historic GPS pings. One row per bus per sample."""
    path = config.GPS_CLEAN if clean else config.GPS_RAW
    df = _read_csv(path)
    if df.empty:
        return _empty(GPS_COLUMNS)

    df.columns = [c.strip() for c in df.columns]
    for col in ("BusID", "RouteID", "Timestamp", "Latitude", "Longitude", "Speed"):
        if col not in df.columns:
            df[col] = pd.NA

    df["BusID"] = df["BusID"].astype("string").str.strip()
    df["RouteID"] = pd.to_numeric(df["RouteID"], errors="coerce")
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors="coerce")
    for col in ("Latitude", "Longitude", "Speed"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["Timestamp", "Latitude", "Longitude"])
    df["RouteID"] = df["RouteID"].fillna(0).astype(int)
    df["Speed"] = df["Speed"].fillna(0.0).astype(float)
    return df[GPS_COLUMNS].sort_values(["BusID", "Timestamp"]).reset_index(drop=True)


# --------------------------------------------------------------------------
# Tickets
# --------------------------------------------------------------------------
def load_tickets(clean: bool = True) -> pd.DataFrame:
    """Ticket sales: one row per route per hour."""
    path = config.TICKETS_CLEAN if clean else config.TICKETS_RAW
    df = _read_csv(path)
    if df.empty:
        return _empty(TICKET_COLUMNS)

    df.columns = [c.strip() for c in df.columns]
    for col in TICKET_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA

    df["RouteID"] = pd.to_numeric(df["RouteID"], errors="coerce")
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors="coerce")
    df["TicketsSold"] = pd.to_numeric(df["TicketsSold"], errors="coerce")

    df = df.dropna(subset=["Timestamp"])
    df["RouteID"] = df["RouteID"].fillna(0).astype(int)
    df["TicketsSold"] = df["TicketsSold"].fillna(0.0).astype(float)
    return df[TICKET_COLUMNS].sort_values(["RouteID", "Timestamp"]).reset_index(drop=True)


# --------------------------------------------------------------------------
# Model output
# --------------------------------------------------------------------------
def load_pred_lookup() -> pd.DataFrame:
    """Hourly demand predictions: ``RouteID, Hour, Predicted``.

    Also accepts the older ``TicketsSold`` column name so previously generated
    files keep working.
    """
    df = _read_csv(config.PRED_LOOKUP)
    if df.empty:
        return _empty(LOOKUP_COLUMNS)

    df.columns = [c.strip() for c in df.columns]
    if "Predicted" not in df.columns and "TicketsSold" in df.columns:
        df = df.rename(columns={"TicketsSold": "Predicted"})
    for col in LOOKUP_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA

    df["RouteID"] = pd.to_numeric(df["RouteID"], errors="coerce")
    df["Hour"] = pd.to_numeric(df["Hour"], errors="coerce")
    df["Predicted"] = pd.to_numeric(df["Predicted"], errors="coerce")

    df = df.dropna(subset=["RouteID", "Hour"])
    df["RouteID"] = df["RouteID"].astype(int)
    df["Hour"] = df["Hour"].astype(int)
    df["Predicted"] = df["Predicted"].fillna(0.0).astype(float)
    return df[LOOKUP_COLUMNS].sort_values(["RouteID", "Hour"]).reset_index(drop=True)


# --------------------------------------------------------------------------
# Schedules
# --------------------------------------------------------------------------
def _load_schedule(path: Path) -> pd.DataFrame:
    df = _read_csv(path)
    if df.empty:
        return _empty(SCHEDULE_COLUMNS)

    df.columns = [c.strip() for c in df.columns]
    for col in SCHEDULE_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA

    df["route_id"] = pd.to_numeric(df["route_id"], errors="coerce")
    df["scheduled_time"] = pd.to_datetime(df["scheduled_time"], errors="coerce")
    for col in ("headway_min", "predicted_demand"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["route_id", "scheduled_time"])
    df["route_id"] = df["route_id"].astype(int)
    return df[SCHEDULE_COLUMNS].sort_values(["route_id", "scheduled_time"]).reset_index(drop=True)


def load_original_schedule() -> pd.DataFrame:
    return _load_schedule(config.ORIGINAL_SCHEDULE)


def load_optimized_schedule() -> pd.DataFrame:
    return _load_schedule(config.OPTIMIZED_SCHEDULE)


# --------------------------------------------------------------------------
# Routes (from config, expressed as a frame)
# --------------------------------------------------------------------------
def load_routes() -> pd.DataFrame:
    """One row per route with its stop list and colour."""
    rows = [
        {
            "route_id": rid,
            "name": meta.get("name", f"Route {rid}"),
            "color": meta.get("color", "#6b7280"),
            "num_stops": len(meta.get("stops", []) or []),
        }
        for rid, meta in sorted(config.routes_by_id().items())
    ]
    return pd.DataFrame(rows, columns=["route_id", "name", "color", "num_stops"])


def load_stops() -> pd.DataFrame:
    """One row per stop across all routes."""
    rows = []
    for rid, meta in sorted(config.routes_by_id().items()):
        for order, stop in enumerate(meta.get("stops", []) or [], start=1):
            rows.append(
                {
                    "route_id": rid,
                    "stop_id": stop["stop_id"],
                    "stop_name": stop["stop_name"],
                    "stop_order": order,
                    "lat": stop["lat"],
                    "lon": stop["lon"],
                }
            )
    return pd.DataFrame(rows, columns=["route_id", "stop_id", "stop_name", "stop_order", "lat", "lon"])
