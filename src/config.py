"""Central configuration and constants.

Every module reads its paths and tunables from here.

The original scripts hard-coded either relative paths (``../data/...``, which
only works if you launch them from inside ``src/``) or absolute Windows paths
(``C:\\Users\\HP\\smart-bus\\data\\...``, which only works on one laptop).
Everything is now resolved relative to this file, and the data directory can be
overridden with the ``DATA_DIR`` environment variable -- useful on Render,
where the filesystem is ephemeral and you may want to mount a disk.
"""

from __future__ import annotations

import os
from pathlib import Path

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent          # repository root
SRC_DIR = BASE_DIR / "src"
WEB_DIR = BASE_DIR / "web"
DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)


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

# --------------------------------------------------------------------------
# Application identity
# --------------------------------------------------------------------------
APP_NAME = "Smart Bus Optimization"
API_TITLE = f"{APP_NAME} API"
API_VERSION = "1.0.0"

# --------------------------------------------------------------------------
# Data cleaning / validation bounds
# --------------------------------------------------------------------------
# Bounding box roughly covering India; anything outside is a bad GPS fix.
LAT_MIN, LAT_MAX = 8.0, 37.0
LON_MIN, LON_MAX = 68.0, 97.0
MAX_SPEED_KMPH = 120.0

# --------------------------------------------------------------------------
# Live simulation
# --------------------------------------------------------------------------
# Wall-clock multiplier for the simulated fleet. 1.0 = real time.
SIM_SPEED = float(os.getenv("SIM_SPEED", "1.0"))

# --------------------------------------------------------------------------
# Service and scheduling knobs
# --------------------------------------------------------------------------
SERVICE_START_HOUR = int(os.getenv("SERVICE_START_HOUR", "6"))
SERVICE_END_HOUR = int(os.getenv("SERVICE_END_HOUR", "22"))

BASE_HEADWAY_MIN = 30   # flat headway used by the "original" (unoptimised) schedule
MIN_HEADWAY_MIN = 8     # never dispatch more frequently than this
MAX_HEADWAY_MIN = 45    # never make riders wait longer than this
STOP_TRAVEL_MIN = 6     # minutes of driving between consecutive stops
BUS_CAPACITY = 60       # seats per bus, used for utilisation metrics

# --------------------------------------------------------------------------
# Network definition
# --------------------------------------------------------------------------
# The synthetic GPS trace for route r starts near (12.95 + 0.01r, 77.59 + 0.01r),
# so the stop coordinates below are laid out along that same corridor, in central
# Bengaluru. This is sample data -- swap in your real GTFS stops when you have them.
ROUTES: dict[int, dict] = {
    1: {
        "route_id": 1,
        "name": "R1 · Majestic ↔ Indiranagar",
        "color": "#2563eb",
        "stops": [
            {"stop_id": "R1S1", "stop_name": "Majestic",        "lat": 12.9550, "lon": 77.5950},
            {"stop_id": "R1S2", "stop_name": "Gandhinagar",     "lat": 12.9569, "lon": 77.5969},
            {"stop_id": "R1S3", "stop_name": "Vidhana Soudha",  "lat": 12.9587, "lon": 77.5987},
            {"stop_id": "R1S4", "stop_name": "Cubbon Park",     "lat": 12.9606, "lon": 77.6006},
            {"stop_id": "R1S5", "stop_name": "MG Road",         "lat": 12.9624, "lon": 77.6024},
            {"stop_id": "R1S6", "stop_name": "Trinity",         "lat": 12.9643, "lon": 77.6043},
            {"stop_id": "R1S7", "stop_name": "Halasuru",        "lat": 12.9661, "lon": 77.6061},
            {"stop_id": "R1S8", "stop_name": "Indiranagar",     "lat": 12.9680, "lon": 77.6080},
        ],
    },
    2: {
        "route_id": 2,
        "name": "R2 · KR Market ↔ Indiranagar",
        "color": "#dc2626",
        "stops": [
            {"stop_id": "R2S1", "stop_name": "KR Market",       "lat": 12.9650, "lon": 77.6050},
            {"stop_id": "R2S2", "stop_name": "Town Hall",       "lat": 12.9669, "lon": 77.6069},
            {"stop_id": "R2S3", "stop_name": "Vidhana Soudha",  "lat": 12.9687, "lon": 77.6087},
            {"stop_id": "R2S4", "stop_name": "Cubbon Park",     "lat": 12.9706, "lon": 77.6106},
            {"stop_id": "R2S5", "stop_name": "MG Road",         "lat": 12.9724, "lon": 77.6124},
            {"stop_id": "R2S6", "stop_name": "Trinity",         "lat": 12.9743, "lon": 77.6143},
            {"stop_id": "R2S7", "stop_name": "Domlur",          "lat": 12.9761, "lon": 77.6161},
            {"stop_id": "R2S8", "stop_name": "Indiranagar",     "lat": 12.9780, "lon": 77.6180},
        ],
    },
}


def route_ids() -> list[int]:
    """All known route ids, sorted."""
    return sorted(ROUTES)


def stops_for(route_id: int) -> list[dict]:
    """Stop list for a route, or an empty list if the route is unknown."""
    return list(ROUTES.get(int(route_id), {}).get("stops", []))


def route_name(route_id: int) -> str:
    return ROUTES.get(int(route_id), {}).get("name", f"Route {route_id}")


def route_color(route_id: int) -> str:
    return ROUTES.get(int(route_id), {}).get("color", "#6b7280")


# --------------------------------------------------------------------------
# CORS
# --------------------------------------------------------------------------
# Comma-separated list of origins allowed to call the API, e.g.
#   ALLOWED_ORIGINS=https://smart-bus.vercel.app,http://localhost:3000
# Defaults to "*" because every endpoint is read-only public demo data.
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
