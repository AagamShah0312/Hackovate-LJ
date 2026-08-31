"""Streamlit dashboard.

Kept as the local / Docker-facing UI: it is the quickest way to poke at the
data while developing. The deployable dashboard is the static ``web/`` site.

Fixes applied to the original version:

* Paths were ``"../data/..."``, so the app only worked when launched from
  inside ``src/`` (and broke outright under ``streamlit run`` from the repo
  root, which is the normal way to start it). Now resolved via ``src.config``.
* It ended with ``time.sleep(15)`` followed by ``st.rerun()``. That sleeps the
  server's own thread: with two viewers open, each waits twice as long, and the
  whole app freezes for 15 seconds at a time. Replaced with
  ``streamlit-autorefresh``, which refreshes on a client-side timer and blocks
  nothing (with a manual-refresh fallback if the package is absent).
* The forecast chart looked for a ``Predicted`` column that ``model.py`` never
  wrote (it wrote ``TicketsSold``), so the predicted line never appeared.
* "Optimized schedule not available" was permanent -- nothing in the project
  ever produced that file. The scheduler now does.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from src import config, data_access, model, scheduler, simulator  # noqa: E402

try:  # optional: only used for the non-blocking refresh timer
    from streamlit_autorefresh import st_autorefresh

    HAS_AUTOREFRESH = True
except ImportError:  # pragma: no cover - graceful degradation
    HAS_AUTOREFRESH = False

st.set_page_config(layout="wide", page_title="Smart Bus Dashboard", page_icon="🚌")


# --------------------------------------------------------------------------
# Data loaders
# --------------------------------------------------------------------------
@st.cache_data(ttl=30)
def demand_frame(route_id: int | None) -> pd.DataFrame:
    """Actual vs predicted tickets per hour, indexed by hour."""
    tickets = data_access.load_tickets()
    lookup = data_access.load_pred_lookup()
    route_ids = [route_id] if route_id is not None else config.route_ids()

    rows = []
    for hour in range(config.SERVICE_START_HOUR, config.SERVICE_END_HOUR):
        actual_total, actual_known = 0.0, False
        predicted_total = 0.0
        for rid in route_ids:
            if not tickets.empty:
                mask = (tickets["RouteID"] == rid) & (tickets["Timestamp"].dt.hour == hour)
                matched = tickets[mask]
                if not matched.empty:
                    actual_total += float(matched["TicketsSold"].mean())
                    actual_known = True
            predicted_total += model.predict(rid, hour, lookup)
        rows.append(
            {
                "Hour": hour,
                "Actual": round(actual_total, 1) if actual_known else None,
                "Predicted": round(predicted_total, 1),
            }
        )
    return pd.DataFrame(rows).set_index("Hour")


# --------------------------------------------------------------------------
# Sidebar
# --------------------------------------------------------------------------
st.sidebar.title("Controls")

route_options = ["All routes"] + [f"R{rid} — {config.route_name(rid)}" for rid in config.route_ids()]
route_choice = st.sidebar.selectbox("Route", route_options)
route_id = None if route_choice.startswith("All") else int(route_choice[1])

refresh_seconds = st.sidebar.selectbox("Refresh every", [0, 2, 5, 10, 30], index=2, format_func=lambda v: "Off" if v == 0 else f"{v}s")

state = simulator.live_state()
scrub = st.sidebar.slider(
    "Scrub simulated time (min)", 0, 175, 0,
    help="Offset the simulated clock through the recorded 3-hour window.",
)
if scrub:
    state = simulator.live_state(at=datetime.now() + timedelta(minutes=scrub))

if refresh_seconds and HAS_AUTOREFRESH:
    st_autorefresh(interval=refresh_seconds * 1000, key="bus-refresh")
elif refresh_seconds:
    st.sidebar.caption("Install `streamlit-autorefresh` for automatic refresh.")

if st.sidebar.button("Refresh now"):
    data_access.invalidate_cache()
    st.rerun()

st.sidebar.caption(f"Data directory: `{config.DATA_DIR}`")


# --------------------------------------------------------------------------
# Header
# --------------------------------------------------------------------------
st.title("🚌 Smart Bus Optimization — Live Demo")
st.caption(
    "Live fleet positions, hourly demand forecasting, and a demand-optimised timetable. "
    "Positions are simulated from the recorded GPS log."
)

buses = pd.DataFrame(state.get("buses", []))
original = scheduler.load_or_build_original()
optimized = data_access.load_optimized_schedule()
if optimized.empty:  # first run: build it, then it is cached to disk
    optimized = scheduler.build_optimized_schedule()
comparison = scheduler.compare_schedules(original, optimized)

# KPI strip
col_a, col_b, col_c, col_d, col_e = st.columns(5)
col_a.metric("Buses tracked", state.get("count", 0))
col_b.metric("Routes / stops", f"{len(config.route_ids())} / {sum(len(config.stops_for(r)) for r in config.route_ids())}")
col_c.metric("Avg speed", f"{buses['Speed'].mean():.1f} km/h" if not buses.empty else "—")
col_d.metric(
    "Avg wait (optimised)",
    f"{comparison['optimized']['avg_wait_min']:.1f} min",
    f"{comparison['deltas']['avg_wait_pct']:+.1f}%",
)
col_e.metric(
    "Utilisation (optimised)",
    f"{comparison['optimized']['utilisation_pct']:.1f}%",
    f"{comparison['deltas']['utilisation_pct']:+.1f}%",
)

st.divider()

# --------------------------------------------------------------------------
# Map + schedules
# --------------------------------------------------------------------------
col1, col2 = st.columns([2, 1])

with col1:
    st.subheader("Live Bus Map")
    if buses.empty:
        st.info("No live state yet. Run `python src/clean_data.py` to build the GPS log.")
    else:
        map_df = buses.rename(columns={"Latitude": "lat", "Longitude": "lon"})
        st.map(map_df[["lat", "lon"]], zoom=13)
        with st.expander("Bus detail", expanded=True):
            st.dataframe(
                map_df[
                    [c for c in ["BusID", "RouteID", "Speed", "OccupancyPct", "ProgressPct", "Status", "Timestamp"] if c in map_df.columns]
                ],
                width="stretch",
                hide_index=True,
            )

with col2:
    st.subheader("Schedules")
    if original.empty:
        st.info("Original schedule not available.")
    else:
        st.caption(f"📅 Original (baseline) — {original['trip_id'].nunique()} trips")
        st.dataframe(original.head(8), width="stretch", hide_index=True)

    if optimized.empty:
        st.info("Optimized schedule not available.")
    else:
        st.caption(f"✅ Optimized — {optimized['trip_id'].nunique()} trips")
        st.dataframe(
            optimized[["trip_id", "stop_name", "scheduled_time", "headway_min", "predicted_demand"]].head(8),
            width="stretch",
            hide_index=True,
        )

    if not original.empty and not optimized.empty:
        base, opt = comparison["original"], comparison["optimized"]
        st.dataframe(
            pd.DataFrame(
                {
                    "Metric": ["Trips", "Avg headway (min)", "Avg wait (min)", "Utilisation (%)"],
                    "Original": [base["trips"], base["avg_headway_min"], base["avg_wait_min"], base["utilisation_pct"]],
                    "Optimized": [opt["trips"], opt["avg_headway_min"], opt["avg_wait_min"], opt["utilisation_pct"]],
                }
            ),
            width="stretch",
            hide_index=True,
        )

# --------------------------------------------------------------------------
# Forecast vs actual
# --------------------------------------------------------------------------
st.subheader("📊 Forecast vs Actual Passenger Demand")
chart_df = demand_frame(route_id)
if chart_df.empty or chart_df["Actual"].isna().all() and chart_df["Predicted"].sum() == 0:
    st.info("Demand data not available yet. Run `python src/model.py`.")
else:
    st.line_chart(chart_df)
    with st.expander("What am I looking at?"):
        st.markdown(
            "With a single day of ticket data the two lines overlap, because the "
            "model is the mean of exactly one observation per hour. Add more days "
            "to `data/ticket_data.csv` and the forecast starts to differ from the "
            "actuals — that gap is the signal the timetable optimiser reacts to."
        )

# --------------------------------------------------------------------------
# Per-route breakdown
# --------------------------------------------------------------------------
st.subheader("Demand by route")
lookup = data_access.load_pred_lookup()
if lookup.empty:
    st.info("No predictions yet. Run `python src/model.py`.")
else:
    pivot = lookup.pivot(index="Hour", columns="RouteID", values="Predicted")
    pivot.columns = [f"R{c}" for c in pivot.columns]
    st.bar_chart(pivot)

st.caption(f"Simulated time {state.get('simulated_time', '—')} · generated {state.get('generated_at', '—')}")
