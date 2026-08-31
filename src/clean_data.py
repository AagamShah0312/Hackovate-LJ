# Script to clean and preprocess data 
# src/clean_data.py
import pandas as pd
from datetime import datetime

gps = pd.read_csv("../data/gps_data.csv", parse_dates=['Timestamp'])
tickets = pd.read_csv("../data/ticket_data.csv", parse_dates=['Timestamp'])

# GPS: drop any lat/lon outside expected bounding box (India ~ 8-37N, 68-97E)
gps = gps[(gps.Latitude.between(8,37)) & (gps.Longitude.between(68,97))]

# forward fill small gaps per BusID
gps = gps.sort_values(['BusID','Timestamp']).groupby('BusID').ffill().reset_index(drop=True)

# Tickets: drop negatives
tickets = tickets[tickets.TicketsSold >= 0]

gps.to_csv("../data/gps_data_clean.csv", index=False)
tickets.to_csv("../data/ticket_data_clean.csv", index=False)
print("Cleaned files saved.")
