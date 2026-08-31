# src/streamlit_app.py
import streamlit as st
import pandas as pd
import json, time, os

st.set_page_config(layout="wide", page_title="Smart Bus Dashboard")

st.title("🚌 Smart Bus Optimization — Live Demo")

# Layout: left (map), right (schedules)
col1, col2 = st.columns([2, 1])

# ==============================
# Live Bus Map
# ==============================
with col1:
    st.subheader("Live Bus Map")
    try:
        state_path = "../data/current_state.json"
        if os.path.exists(state_path):
            state = json.load(open(state_path))

            # Handle both formats (dict with buses OR flat dict)
            if "buses" in state and isinstance(state["buses"], list):
                df_map = pd.DataFrame(state["buses"])
            else:
                df_map = pd.DataFrame([state])

            # Normalize column names
            df_map.rename(
                columns={"Latitude": "lat", "Longitude": "lon"}, inplace=True
            )

            if {"lat", "lon"}.issubset(df_map.columns):
                st.map(df_map[["lat", "lon"]])
                st.dataframe(df_map)
            else:
                st.warning("No latitude/longitude data in state file.")
        else:
            st.info("No live state yet.")
    except Exception as e:
        st.error(f"Error loading live bus map: {e}")

# ==============================
# Schedules
# ==============================
with col2:
    st.subheader("Schedules")
    try:
        orig_path = "../data/original_schedule.csv"
        opt_path = "../data/optimized_schedule.csv"

        if os.path.exists(orig_path):
            orig = pd.read_csv(orig_path)
            st.write("📅 Original Schedule (sample):", orig.head())
        else:
            st.info("Original schedule not available.")

        if os.path.exists(opt_path):
            opt = pd.read_csv(opt_path)
            st.write("✅ Optimized Schedule (sample):", opt.head())
        else:
            st.info("Optimized schedule not available.")
    except Exception as e:
        st.error(f"Error loading schedules: {e}")

# ==============================
# Forecast vs Actual
# ==============================
st.subheader("📊 Forecast vs Actual Passenger Demand")
try:
    pred_path = "../data/pred_lookup.csv"
    actual_path = "../data/ticket_data_clean.csv"

    if os.path.exists(pred_path) and os.path.exists(actual_path):
        pred = pd.read_csv(pred_path)
        actual = pd.read_csv(actual_path, parse_dates=["Timestamp"])

        # Aggregate actual demand per hour
        actual_by_hour = actual.groupby(actual.Timestamp.dt.hour)["TicketsSold"].sum()

        chart_df = pd.DataFrame({
            "Hour": actual_by_hour.index,
            "Actual": actual_by_hour.values
        }).set_index("Hour")

        # If predictions available, merge
        if "Predicted" in pred.columns and "Timestamp" in pred.columns:
            pred_by_hour = pred.groupby(pd.to_datetime(pred["Timestamp"]).dt.hour)["Predicted"].sum()
            chart_df["Predicted"] = pred_by_hour

        st.line_chart(chart_df)
    else:
        st.info("Prediction or Actual ticket data not available yet.")
except Exception as e:
    st.error(f"Error loading forecast vs actual: {e}")

# ==============================
# Auto-refresh every 15 seconds
# ==============================
time.sleep(15)
try:
    st.rerun()  # New Streamlit versions
except:
    try:
        st.experimental_rerun()  # Backward compatibility
    except:
        pass
