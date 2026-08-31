# Script to generate synthetic GPS and ticket data 
# src/generate_data.py
import pandas as pd
import numpy as np
from datetime import datetime, timedelta

np.random.seed(0)

def generate_gps(num_routes=2, buses_per_route=3, start_time='2025-09-13 08:00:00', minutes=180):
    start = datetime.fromisoformat(start_time)
    rows=[]
    for route in range(1, num_routes+1):
        for bus in range(1, buses_per_route+1):
            bus_id = f"R{route}B{bus}"
            # make a simple linear path (lat/lon jitter)
            lat, lon = 12.95 + route*0.01, 77.59 + route*0.01
            for m in range(0, minutes, 5):
                ts = start + timedelta(minutes=m)
                lat += 0.001*np.random.randn()
                lon += 0.001*np.random.randn()
                speed = max(5, 25 + 5*np.random.randn())
                rows.append([bus_id, route, ts.isoformat(sep=' '), lat, lon, round(speed,1)])
    df = pd.DataFrame(rows, columns=['BusID','RouteID','Timestamp','Latitude','Longitude','Speed'])
    return df

def generate_tickets(num_routes=2, start_time='2025-09-13 08:00:00', hours=10):
    start = datetime.fromisoformat(start_time)
    rows=[]
    for route in range(1, num_routes+1):
        for h in range(hours):
            ts = start + timedelta(hours=h)
            # peak hours 8-10 and 17-19
            hour = ts.hour
            base = 50 if 8<=hour<=10 or 17<=hour<=19 else 10
            sold = max(0, int(base + 15*np.random.randn()))
            rows.append([route, ts.isoformat(sep=' '), sold])
    df = pd.DataFrame(rows, columns=['RouteID','Timestamp','TicketsSold'])
    return df

if __name__ == "__main__":
    gps = generate_gps(num_routes=2, buses_per_route=3)
    tickets = generate_tickets(num_routes=2)
    gps.to_csv("..\\data\\gps_data.csv", index=False)
    tickets.to_csv("../data/ticket_data.csv", index=False)
    print("Data generated to data/ directory")
