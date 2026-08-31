"""Live fleet simulator.

The original ``simulator.py`` had three problems that stopped it from ever
producing a live picture:

1. It read and wrote hard-coded Windows paths (``C:\\Users\\HP\\smart-bus\\...``).
2. There was a bare ``exit()`` on line 18 -- left over from debugging -- so the
   publishing loop below it was dead code that never ran.
3. It replayed the CSV as a *background writer*: a long-running process that
   mutated ``current_state.json`` on disk. That state disappears whenever the
   process dies, which is exactly what happens on Render every deploy, and it
   cannot work at all on a serverless platform (no background process).

This version computes the same thing **on demand, from the wall clock**:

* The cleaned GPS log gives every bus a polyline in time.
* Wall-clock seconds are mapped into that log's time window, so the fleet
  drives its recorded route over and over, moving in real time.
* Buses are given evenly spread phase offsets so they are not all sitting on
  top of each other at sample 0.
* ``python src/simulator.py --write`` still publishes ``current_state.json``
  and appends to ``live_log.csv`` if you want the on-disk artefacts.

Nothing is stored between requests, so the API is safe to run multi-process
and behind a load balancer.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src import config, data_access, model, scheduler  # noqa: E402


# --------------------------------------------------------------------------
# Track preparation
# --------------------------------------------------------------------------
class _Tracks:
    """Per-bus polylines, ready for O(log n) interpolation."""

    def __init__(self) -> None:
        gps = data_access.load_gps()
        self.empty = gps.empty
        if self.empty:
            self.buses: dict[str, dict] = {}
            self.start = self.end = None
            self.cycle_seconds = 0.0
            return

        # The admin roster is the source of truth for which route a bus is on;
        # the GPS log is only its movement history. Preferring the roster means
        # reassigning a bus in the admin takes effect immediately, even if its
        # recorded track has not been regenerated yet.
        roster = {str(b["bus_id"]): int(b["route_id"]) for b in config.buses()}

        buses: dict[str, dict] = {}
        for bus_id, group in gps.groupby("BusID", sort=True):
            g = group.sort_values("Timestamp")
            buses[str(bus_id)] = {
                "route_id": roster.get(str(bus_id), int(g["RouteID"].iloc[0])),
                "times": g["Timestamp"].to_numpy("datetime64[ns]"),
                "lat": g["Latitude"].to_numpy(dtype=float),
                "lon": g["Longitude"].to_numpy(dtype=float),
                "speed": g["Speed"].to_numpy(dtype=float),
            }

        self.buses = buses
        self.start = gps["Timestamp"].min()
        self.end = gps["Timestamp"].max()
        self.cycle_seconds = max((self.end - self.start).total_seconds(), 1.0)


def _wrap(tracks: _Tracks, when: datetime) -> datetime:
    """Fold an arbitrary timestamp into the log's window, cyclically."""
    elapsed = (when - tracks.start).total_seconds()
    return tracks.start + timedelta(seconds=elapsed % tracks.cycle_seconds)


def _interpolate(bus: dict, when: datetime) -> dict:
    """Position, speed and heading of one bus at ``when``."""
    times = bus["times"]

    # A bus with a single ping cannot be interpolated between anything. Without
    # this guard the arithmetic below indexes with -1 and silently relies on
    # numpy's negative-index wraparound to produce the right answer.
    if len(times) < 2:
        return {
            "lat": round(float(bus["lat"][0]), 6),
            "lon": round(float(bus["lon"][0]), 6),
            "speed": round(float(bus["speed"][0]), 1),
            "heading": 0.0,
        }

    target = np.datetime64(when, "ns")
    idx = int(np.searchsorted(times, target, side="right"))
    idx = min(max(idx, 1), len(times) - 1)
    lo, hi = idx - 1, idx

    t_lo = pd.Timestamp(times[lo])
    t_hi = pd.Timestamp(times[hi])
    span = (t_hi - t_lo).total_seconds()
    frac = float(np.clip((when - t_lo).total_seconds() / span, 0.0, 1.0)) if span > 0 else 0.0

    lat = bus["lat"][lo] + frac * (bus["lat"][hi] - bus["lat"][lo])
    lon = bus["lon"][lo] + frac * (bus["lon"][hi] - bus["lon"][lo])
    speed = bus["speed"][lo] + frac * (bus["speed"][hi] - bus["speed"][lo])

    # Heading: use the next sample so it points where the bus is going.
    nxt = min(hi + 1, len(times) - 1)
    d_lat = bus["lat"][nxt] - bus["lat"][lo]
    d_lon = bus["lon"][nxt] - bus["lon"][lo]
    heading = (math.degrees(math.atan2(d_lon, d_lat)) + 360) % 360

    return {
        "lat": round(float(lat), 6),
        "lon": round(float(lon), 6),
        "speed": round(float(speed), 1),
        "heading": round(float(heading), 1),
    }


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------
def live_state(at: datetime | str | None = None, route_id: int | None = None) -> dict:
    """Where every bus is right now.

    ``at``
        Optional timestamp (datetime or ISO-8601 string) to evaluate instead of
        the current wall clock. Handy for demos and for tests.
    ``route_id``
        Optional filter.
    """
    tracks = _Tracks()
    now = datetime.now()

    s = config.settings()
    sim_speed = max(float(s["sim_speed"]), 0.0)
    capacity = max(float(s["bus_capacity"]), 1)
    trips_per_hour = scheduler.trips_per_hour()
    default_departures = max(60 // max(int(s["base_headway_min"]), 1), 1)

    if tracks.empty:
        return {
            "generated_at": now.isoformat(timespec="seconds"),
            "simulated_time": None,
            "window": None,
            "count": 0,
            "buses": [],
        }

    if at is None:
        elapsed = time.time() * sim_speed
        base = tracks.start + timedelta(seconds=elapsed % tracks.cycle_seconds)
    else:
        when = pd.to_datetime(at).to_pydatetime()
        if when.tzinfo is not None:
            when = when.replace(tzinfo=None)
        base = _wrap(tracks, when)

    buses = []
    ids = sorted(tracks.buses)
    for i, bus_id in enumerate(ids):
        bus = tracks.buses[bus_id]
        if route_id is not None and bus["route_id"] != int(route_id):
            continue

        # Spread the fleet evenly around the loop so they are not stacked.
        phase = timedelta(seconds=tracks.cycle_seconds * i / len(ids))
        when = _wrap(tracks, base + phase)
        point = _interpolate(bus, when)

        # Hourly demand has to be shared across every departure in that hour,
        # otherwise a busy hour would report every single bus as 100% full.
        departures = trips_per_hour.get((bus["route_id"], when.hour)) or default_departures
        load = model.predict(bus["route_id"], when.hour) / max(departures, 1)
        occupancy = min(100.0, 100.0 * load / capacity)

        buses.append(
            {
                "BusID": bus_id,
                "RouteID": bus["route_id"],
                "RouteName": config.route_name(bus["route_id"]),
                "Color": config.route_color(bus["route_id"]),
                "Timestamp": when.isoformat(timespec="seconds"),
                "Latitude": point["lat"],
                "Longitude": point["lon"],
                "Speed": point["speed"],
                "HeadingDeg": point["heading"],
                "ProgressPct": round(
                    100.0 * ((when - tracks.start).total_seconds() / tracks.cycle_seconds), 1
                ),
                "OccupancyPct": round(occupancy, 1),
                "Status": "Moving" if point["speed"] >= 5 else "Idle",
            }
        )

    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "simulated_time": base.isoformat(timespec="seconds"),
        "window": {
            "start": tracks.start.isoformat(timespec="seconds"),
            "end": tracks.end.isoformat(timespec="seconds"),
            "cycle_seconds": round(tracks.cycle_seconds, 1),
        },
        "count": len(buses),
        "buses": buses,
    }


def publish_state(at: datetime | str | None = None, append_log: bool = True) -> dict:
    """Write ``current_state.json`` and (optionally) append to ``live_log.csv``."""
    state = live_state(at)
    config.CURRENT_STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")

    if append_log:
        rows = [
            {
                "RouteID": b["RouteID"],
                "Timestamp": b["Timestamp"],
                "Latitude": b["Latitude"],
                "Longitude": b["Longitude"],
                "Speed": b["Speed"],
            }
            for b in state["buses"]
        ]
        frame = pd.DataFrame(rows, columns=["RouteID", "Timestamp", "Latitude", "Longitude", "Speed"])
        needs_header = not config.LIVE_LOG.exists() or config.LIVE_LOG.stat().st_size == 0
        frame.to_csv(config.LIVE_LOG, mode="a", header=needs_header, index=False)

    return state


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate the live bus fleet.")
    parser.add_argument("--at", help="ISO timestamp to evaluate instead of now.")
    parser.add_argument("--route", type=int, help="Only show this route id.")
    parser.add_argument("--write", action="store_true", help="Publish to current_state.json / live_log.csv.")
    parser.add_argument(
        "--loop",
        type=float,
        metavar="SECONDS",
        help="Keep publishing every SECONDS (the original simulator's behaviour).",
    )
    args = parser.parse_args()

    if args.loop:
        print(f"Publishing every {args.loop}s. Ctrl-C to stop.")
        try:
            while True:
                state = publish_state(at=args.at, append_log=True)
                print(f"Published {state['count']} buses @ {state['simulated_time']}")
                time.sleep(args.loop)
        except KeyboardInterrupt:
            print("\nStopped.")
        return

    if args.write:
        state = publish_state(at=args.at, append_log=True)
        print(f"Wrote {config.CURRENT_STATE} and appended to {config.LIVE_LOG}")
    else:
        state = live_state(at=args.at, route_id=args.route)

    print(json.dumps(state, indent=2))


if __name__ == "__main__":
    main()
