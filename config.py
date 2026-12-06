"""Shared settings for the extract/load/ML scripts.

Everything can be overridden with environment variables, which is how the
Airflow containers point the scripts at the right database and season.
Defaults match the local setup.
"""

import os

DB_URL = os.environ.get(
    "DATABASE_URL", "postgresql://football:football@localhost:5432/football_db"
)

# FPL season being tracked, e.g. "2026-27". Drives output folders
# (data/FPL/<start year>), the Understat/FBref season and the season label
# on model predictions.
SEASON = os.environ.get("FPL_SEASON", "2025-26")
SEASON_START = int(SEASON[:4])

FPL_DIR = os.path.join("data", "FPL", str(SEASON_START))
UNDERSTAT_DIR = os.path.join("data", "EPL", str(SEASON_START))
