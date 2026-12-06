# football-intelligence
End-to-end football data pipeline ingesting Understat and FPL data across the EPL, La Liga, Bundesliga, Serie A and Ligue 1 for multi-league analytics and player performance intelligence.

## Scheduling with Airflow

The pipeline runs in Airflow (Docker Compose, LocalExecutor). It writes to the
existing `football-db` Postgres container, so start that first.

```sh
cd airflow
docker compose up -d --build     # UI at http://localhost:8080
```

Two DAGs (`airflow/dags/fpl_pipeline.py`):

- **`fpl_gameweek_pipeline`**: checks every 2 hours whether FPL has finished
  and finalised a new gameweek. If it has, the run extracts FPL, Understat and
  FBref data, loads the raw tables, runs `dbt build`, then scores the previous
  predictions and saves new ones. If not, the run is skipped. Processed
  gameweeks are recorded in the `pipeline_runs` table. If Understat or FBref
  fails, that source keeps its previous data and the FPL data still goes
  through.
- **`fpl_weekly_retrain`**: retrains and recalibrates the points model on
  Mondays at 06:00 UTC.

Each task runs one step of `pipeline.py`, so you can run any step locally:

```sh
python pipeline.py check-gw      # prints the new GW, or exits 99 if none
python pipeline.py extract-fpl
python pipeline.py load-fpl
```

The season is set by `FPL_SEASON` (default `2026-27`). The database is set by
`DATABASE_URL`. See `config.py`.

The API serves the latest predictions the pipeline saved. After a run, call
`POST /predict/refresh` (or restart the API) to pick them up.
