"""Demand model: expected ticket sales per route per hour.

This is a deliberately simple, fully explainable baseline -- it is a lookup
table, not a neural network, and that is the right call for a first version:

    predicted(route, hour) = mean tickets sold on that route at that hour

Why a lookup is a legitimate model here:

* It needs no training infrastructure and no serialised artifact to ship.
* It is deterministic, so the dashboard and the API always agree.
* Every prediction can be traced back to the handful of rows it came from.
* It degrades gracefully: an unseen (route, hour) falls back to the route
  average, then the global average, then 0 -- it never raises.

Swapping in scikit-learn later means replacing :func:`build_lookup` and
:func:`predict`; nothing else in the codebase reads the model directly.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from src import config, data_access  # noqa: E402


def build_lookup(tickets: pd.DataFrame | None = None) -> pd.DataFrame:
    """Average tickets sold per route per hour.

    Returns a frame with columns ``RouteID, Hour, Predicted``.
    """
    if tickets is None:
        tickets = data_access.load_tickets()

    if tickets.empty:
        return data_access._empty(data_access.LOOKUP_COLUMNS)

    df = tickets.copy()
    df["Hour"] = df["Timestamp"].dt.hour
    lookup = (
        df.groupby(["RouteID", "Hour"], as_index=False)["TicketsSold"]
        .mean()
        .rename(columns={"TicketsSold": "Predicted"})
    )
    lookup["Predicted"] = lookup["Predicted"].round(2)
    lookup["RouteID"] = lookup["RouteID"].astype(int)
    lookup["Hour"] = lookup["Hour"].astype(int)
    return lookup[["RouteID", "Hour", "Predicted"]].sort_values(["RouteID", "Hour"]).reset_index(drop=True)


def predict(route_id: int, hour: int, lookup: pd.DataFrame | None = None) -> float:
    """Predicted tickets for ``route_id`` during ``hour`` (0-23).

    Falls back to the route's average, then the global average, then 0.0.
    """
    if lookup is None:
        lookup = data_access.load_pred_lookup()

    if lookup.empty:
        return 0.0

    route_id, hour = int(route_id), int(hour) % 24
    match = lookup[(lookup["RouteID"] == route_id) & (lookup["Hour"] == hour)]
    if not match.empty:
        return float(match["Predicted"].iloc[0])

    same_route = lookup[lookup["RouteID"] == route_id]
    if not same_route.empty:
        return float(same_route["Predicted"].mean())

    return float(lookup["Predicted"].mean())


def save_lookup(lookup: pd.DataFrame | None = None) -> pd.DataFrame:
    """Build (if needed) and persist the lookup table to ``data/pred_lookup.csv``."""
    if lookup is None:
        lookup = build_lookup()
    lookup.to_csv(config.PRED_LOOKUP, index=False)
    data_access.invalidate_cache()
    return lookup


def main() -> None:
    lookup = save_lookup()
    print(f"Saved {len(lookup)} hourly predictions -> {config.PRED_LOOKUP}")
    if not lookup.empty:
        peak = lookup.loc[lookup["Predicted"].idxmax()]
        print(f"Busiest slot: route {int(peak.RouteID)} at {int(peak.Hour):02d}:00 "
              f"({peak.Predicted:.1f} tickets/hr)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the hourly demand lookup table.")
    parser.parse_args()
    main()
