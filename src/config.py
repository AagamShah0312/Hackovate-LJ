"""Central configuration and constants.

Two kinds of value live here:

**Static** — things that are genuinely fixed: validation bounds, the app name,
the CORS policy. These are plain module constants.

**Defaults** — the route network, the bus roster and the scheduling knobs.
These seed ``data/routes.json`` and ``data/settings.json`` the first time the
app runs. After that the JSON files win, so an admin can change them at
runtime. Read them through the accessor functions (:func:`routes`,
:func:`settings`, :func:`setting`) rather than importing the ``DEFAULT_*``
names, otherwise you will be reading the seed value instead of the live one.

The original scripts hard-coded either relative paths (``../data/...``, which
only works if you launch them from inside ``src/``) or absolute Windows paths
(``C:\\Users\\HP\\smart-bus\\data\\...``, which only works on one laptop).
Everything is now resolved relative to this file, and the data directory can be
overridden with the ``DATA_DIR`` environment variable.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import store  # noqa: E402  (store imports nothing from src -> no cycle)

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent          # repository root
SRC_DIR = BASE_DIR / "src"
WEB_DIR = BASE_DIR / "web"
DATA_DIR = store.DATA_DIR


def data_path(filename: str) -> Path:
    """Absolute path of ``filename`` inside the data directory."""
    return DATA_DIR / filename


# Raw (generated) inputs
GPS_RAW = data_path("gps_data.csv")
TICKETS_RAW = data_path("ticket_data.csv")

# Derived / cleaned artefacts
GPS_CLEAN = data_path("gps_data_clean.csv")
TICKETS_CLEAN = data_path("ticket_data_clean.csv")
PRED_LOOKUP = data_path("pred_lookup.csv")
ORIGINAL_SCHEDULE = data_path("original_schedule.csv")
OPTIMIZED_SCHEDULE = data_path("optimized_schedule.csv")

# Runtime outputs (kept for the CLI simulator; the API computes state on the fly)
LIVE_LOG = data_path("live_log.csv")
CURRENT_STATE = data_path("current_state.json")

# Mutable admin state (see src/store.py)
ROUTES_FILE = store.ROUTES_FILE
SETTINGS_FILE = store.SETTINGS_FILE

# --------------------------------------------------------------------------
# Application identity
# --------------------------------------------------------------------------
APP_NAME = "Smart Bus Optimization"
API_TITLE = f"{APP_NAME} API"
API_VERSION = "1.1.0"

# --------------------------------------------------------------------------
# Data cleaning / validation bounds (static)
# --------------------------------------------------------------------------
# Bounding box roughly covering India; anything outside is a bad GPS fix.
LAT_MIN, LAT_MAX = 8.0, 37.0
LON_MIN, LON_MAX = 68.0, 97.0
MAX_SPEED_KMPH = 120.0

# --------------------------------------------------------------------------
# CORS
# --------------------------------------------------------------------------
# Comma-separated list of origins allowed to call the API, e.g.
#   ALLOWED_ORIGINS=https://smart-bus.vercel.app,http://localhost:3000
# Defaults to "*" because the public endpoints are read-only demo data.
# An empty or missing value must fall back to "*" -- an empty list would mean
# "allow nothing", which silently breaks the dashboard.
_raw_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
ALLOWED_ORIGINS = _raw_origins or ["*"]

# --------------------------------------------------------------------------
# Defaults for the mutable network (seed for data/routes.json)
# --------------------------------------------------------------------------
# The synthetic GPS trace for route r starts near (12.95 + 0.01r, 77.59 + 0.01r),
# so the stop coordinates below are laid out along that same corridor, in central
# Bengaluru. This is sample data -- swap in your real GTFS stops when you have
# them.
DEFAULT_ROUTES: list[dict] = [
    {
        "route_id": 1,
        "name": "R1 · Majestic ↔ Indiranagar",
        "color": "#2563eb",
        "stops": [
            {"stop_id": "R1S1", "stop_name": "Majestic",       "lat": 12.9550, "lon": 77.5950},
            {"stop_id": "R1S2", "stop_name": "Gandhinagar",    "lat": 12.9569, "lon": 77.5969},
            {"stop_id": "R1S3", "stop_name": "Vidhana Soudha", "lat": 12.9587, "lon": 77.5987},
            {"stop_id": "R1S4", "stop_name": "Cubbon Park",    "lat": 12.9606, "lon": 77.6006},
            {"stop_id": "R1S5", "stop_name": "MG Road",        "lat": 12.9624, "lon": 77.6024},
            {"stop_id": "R1S6", "stop_name": "Trinity",        "lat": 12.9643, "lon": 77.6043},
            {"stop_id": "R1S7", "stop_name": "Halasuru",       "lat": 12.9661, "lon": 77.6061},
            {"stop_id": "R1S8", "stop_name": "Indiranagar",    "lat": 12.9680, "lon": 77.6080},
        ],
    },
    {
        "route_id": 2,
        "name": "R2 · KR Market ↔ Indiranagar",
        "color": "#dc2626",
        "stops": [
            {"stop_id": "R2S1", "stop_name": "KR Market",      "lat": 12.9650, "lon": 77.6050},
            {"stop_id": "R2S2", "stop_name": "Town Hall",      "lat": 12.9669, "lon": 77.6069},
            {"stop_id": "R2S3", "stop_name": "Vidhana Soudha", "lat": 12.9687, "lon": 77.6087},
            {"stop_id": "R2S4", "stop_name": "Cubbon Park",    "lat": 12.9706, "lon": 77.6106},
            {"stop_id": "R2S5", "stop_name": "MG Road",        "lat": 12.9724, "lon": 77.6124},
            {"stop_id": "R2S6", "stop_name": "Trinity",        "lat": 12.9743, "lon": 77.6143},
            {"stop_id": "R2S7", "stop_name": "Domlur",         "lat": 12.9761, "lon": 77.6161},
            {"stop_id": "R2S8", "stop_name": "Indiranagar",    "lat": 12.9780, "lon": 77.6180},
        ],
    },
]

# Mirrors the buses produced by src/generate_data.py. "synthetic" marks buses
# whose GPS track was generated from the route path, which means the admin may
# regenerate it (real GPS data must never be overwritten).
DEFAULT_BUSES: list[dict] = [
    {"bus_id": f"R{route}B{bus}", "route_id": route, "synthetic": True}
    for route in (1, 2)
    for bus in (1, 2, 3)
]

# --------------------------------------------------------------------------
# Defaults for the mutable settings (seed for data/settings.json)
# --------------------------------------------------------------------------
DEFAULT_SETTINGS: dict[str, float] = {
    "service_start_hour": 6,     # first departure of the day
    "service_end_hour": 22,      # last departure of the day
    "base_headway_min": 30,      # flat headway of the unoptimised baseline
    "min_headway_min": 8,        # never dispatch more often than this
    "max_headway_min": 45,       # never make riders wait longer than this
    "stop_travel_min": 6,        # minutes of driving between consecutive stops
    "bus_capacity": 60,          # seats per bus, used for utilisation metrics
    "sim_speed": 1.0,            # wall-clock multiplier for the simulation
}


# --------------------------------------------------------------------------
# Runtime accessors -- read the LIVE values, not the defaults
# --------------------------------------------------------------------------
def routes() -> list[dict]:
    """Current routes, each with its ordered ``stops`` list."""
    return store.load_routes()


def routes_by_id() -> dict[int, dict]:
    """Current routes keyed by id."""
    return {int(r["route_id"]): r for r in routes()}


def route_ids() -> list[int]:
    """All known route ids, sorted."""
    return sorted(int(r["route_id"]) for r in routes())


def stops_for(route_id: int) -> list[dict]:
    """Stop list for a route, or an empty list if the route is unknown."""
    return list(routes_by_id().get(int(route_id), {}).get("stops", []))


def route_name(route_id: int) -> str:
    meta = routes_by_id().get(int(route_id), {})
    return meta.get("name", f"Route {route_id}")


def route_color(route_id: int) -> str:
    return routes_by_id().get(int(route_id), {}).get("color", "#6b7280")


def settings() -> dict[str, float]:
    """All current settings (defaults merged with whatever the admin saved)."""
    return store.load_settings()


def setting(key: str, default=None):
    """One current setting."""
    return store.load_settings().get(key, default)


def buses() -> list[dict]:
    """Current bus roster: ``[{"bus_id", "route_id", "synthetic"}, ...]``."""
    return store.load_buses()
