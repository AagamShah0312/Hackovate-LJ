import pandas as pd
import os

# Get the absolute path to the CSV
base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # smart-bus folder
csv_path = os.path.join(base_dir, 'data', 'original_schedule.csv')

# Read CSV without parse_dates first
sched = pd.read_csv(csv_path)

# Strip any extra whitespace from column names
sched.columns = sched.columns.str.strip()

# Now safely parse the scheduled_time column as datetime
sched['scheduled_time'] = pd.to_datetime(sched['scheduled_time'], errors='coerce')

# Optional: check first few rows
print(sched.head())
print(sched.dtypes)
