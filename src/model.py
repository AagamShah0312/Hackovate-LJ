# ML model for demand prediction 
# src/model.py (baseline)
import pandas as pd
import os
tickets = pd.read_csv(os.path.join("..", "data", "ticket_data_clean.csv"), parse_dates=['Timestamp'])
tickets['Hour'] = tickets['Timestamp'].dt.hour
lookup = tickets.groupby(['RouteID','Hour'])['TicketsSold'].mean().reset_index()
lookup.to_csv("../data/pred_lookup.csv", index=False)
print("Saved hourly average lookup.")
