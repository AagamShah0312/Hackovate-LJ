# Script to simulate bus movement 
# src/simulator.py
import pandas as pd, time, json, os
from datetime import datetime

gps = pd.read_csv(r"C:\Users\HP\smart-bus\data\gps_data_clean.csv", parse_dates=['Timestamp'])
gps = gps.sort_values('Timestamp')

OUT = r"C:\Users\HP\smart-bus\data\current_state.json"
LOG = r"C:\Users\HP\smart-bus\data\live_log.csv"


# make log if not exists
if not os.path.exists(LOG):
    gps.head(0).to_csv(LOG, index=False)

print("Columns in gps_data_clean.csv:", gps.columns.tolist())
exit()

for _, row in gps.iterrows():
    state = {
        'BusID': row.BusID,
        'RouteID': int(row.RouteID),
        'Timestamp': str(row.Timestamp),
        'Latitude': float(row.Latitude),
        'Longitude': float(row.Longitude),
        'Speed': float(row.Speed)
    }
    with open(OUT, 'w') as f:
        json.dump(state, f)
    # append to log for historical playback
    pd.DataFrame([state]).to_csv(LOG, mode='a', header=False, index=False)
    print("Published", state['BusID'], state['Timestamp'])
    time.sleep(1)  # 1 second per record (tweak for speed)
