"""Generate the synthetic GPS and ticket data that the rest of the project reads.

Nothing here talks to the network or to a real depot: it fabricates a plausible
morning of bus operations so the pipeline has something to chew on. Two CSVs
come out of it:

``data/gps_data.csv``
    One row per bus per 5-minute sample: ``BusID, RouteID, Timestamp,
    Latitude, Longitude, Speed``. Buses perform a slow random walk around their
    route's start coordinate.

``data/ticket_data.csv``
    One row per route per hour: ``RouteID, Timestamp, TicketsSold``. Sales have
    a morning peak (08:00-10:00) and an evening peak (17:00-19:00).

The original script wrote the GPS file to ``"..\\\\data\\\\gps_data.csv"`` -- a
Windows path that, on Linux/macOS, silently creates a file literally named
``..\\data\\gps_data.csv`` in the current directory. Paths now come from
``src.config``.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src import config  # noqa: E402

DEFAULT_START = "2025-09-13 08:00:00"
GPS_COLUMNS = ["BusID", "RouteID", "Timestamp", "Latitude", "Longitude", "Speed"]
TICKET_COLUMNS = ["RouteID", "Timestamp", "TicketsSold"]


def generate_gps(
    num_routes: int = 2,
    buses_per_route: int = 3,
    start_time: str = DEFAULT_START,
    minutes: int = 180,
) -> pd.DataFrame:
    """Fabricate GPS pings for ``num_routes * buses_per_route`` buses."""
    start = datetime.fromisoformat(start_time)
    rows = []
    for route in range(1, num_routes + 1):
        for bus in range(1, buses_per_route + 1):
            bus_id = f"R{route}B{bus}"
            # Each route starts at a slightly different corner of the city.
            lat, lon = 12.95 + route * 0.01, 77.59 + route * 0.01
            for m in range(0, minutes, 5):
                ts = start + timedelta(minutes=m)
                lat += 0.001 * np.random.randn()
                lon += 0.001 * np.random.randn()
                speed = max(5, 25 + 5 * np.random.randn())
                rows.append([bus_id, route, ts.isoformat(sep=" "), lat, lon, round(speed, 1)])
    return pd.DataFrame(rows, columns=GPS_COLUMNS)


def generate_tickets(
    num_routes: int = 2,
    start_time: str = DEFAULT_START,
    hours: int = 10,
) -> pd.DataFrame:
    """Fabricate hourly ticket sales per route."""
    start = datetime.fromisoformat(start_time)
    rows = []
    for route in range(1, num_routes + 1):
        for h in range(hours):
            ts = start + timedelta(hours=h)
            hour = ts.hour
            base = 50 if (8 <= hour <= 10 or 17 <= hour <= 19) else 10
            sold = max(0, int(base + 15 * np.random.randn()))
            rows.append([route, ts.isoformat(sep=" "), sold])
    return pd.DataFrame(rows, columns=TICKET_COLUMNS)


def generate_all(seed: int = 0, num_routes: int = 2, buses_per_route: int = 3) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Generate both datasets.

    The seed is applied once, before either generator runs, because the two
    generators draw from one shared random stream. Seeding this way reproduces
    the CSVs already committed in ``data/`` byte for byte.
    """
    np.random.seed(seed)
    gps = generate_gps(num_routes=num_routes, buses_per_route=buses_per_route)
    tickets = generate_tickets(num_routes=num_routes)
    return gps, tickets


def main(seed: int = 0, num_routes: int = 2, buses_per_route: int = 3) -> None:
    gps, tickets = generate_all(seed=seed, num_routes=num_routes, buses_per_route=buses_per_route)
    gps.to_csv(config.GPS_RAW, index=False)
    tickets.to_csv(config.TICKETS_RAW, index=False)
    print(f"Wrote {len(gps):>5} GPS rows    -> {config.GPS_RAW}")
    print(f"Wrote {len(tickets):>5} ticket rows -> {config.TICKETS_RAW}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate synthetic bus GPS and ticket data.")
    parser.add_argument("--seed", type=int, default=0, help="Random seed (0 reproduces the committed data).")
    parser.add_argument("--routes", type=int, default=2, help="Number of routes.")
    parser.add_argument("--buses-per-route", type=int, default=3, help="Buses per route.")
    args = parser.parse_args()
    main(seed=args.seed, num_routes=args.routes, buses_per_route=args.buses_per_route)
