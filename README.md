# football-intelligence

End-to-end Fantasy Premier League (FPL) data platform: it scrapes FPL, Understat and historical data, models it in Postgres with dbt, predicts each player's points for the next three gameweeks, and answers plain-English questions about the data using Claude. Airflow runs the pipeline automatically after every finished gameweek.

**Stack:** Python 3.13 · PostgreSQL 15 · dbt-postgres · scikit-learn · FastAPI · Streamlit · Apache Airflow 3.4 · Docker · Claude Sonnet 5.5

## How it fits together

```
FPL API, Understat, FBref ──► extractors ──► data/ CSVs ──► load_csv.py ──► raw tables
Vaastav archive (one-off) ──────────────────────────────────────────────────► raw tables
raw tables ──► dbt (staging ► intermediate ► marts) ──► ml.py ──► model_predictions
marts + predictions ──► FastAPI (:8000) · NL query via Claude ──► Streamlit (:8501)
Airflow (:8080) runs extract ► load ► dbt ► predict when a new gameweek is finalised
```

## Quick start

```bash
uv sync
echo ANTHROPIC_API_KEY=sk-ant-... > .env
docker start football-db                 # or create it: see docs/running.md

cd airflow && docker compose up -d --build   # schedule the pipeline (UI: localhost:8080)
cd .. && uv run streamlit run app.py         # ask questions (localhost:8501)
uv run uvicorn api:app --port 8000           # API (localhost:8000/docs)
```

Run any pipeline step by hand with `uv run python pipeline.py <step>` (`check-gw`, `extract-fpl`, `load-fpl`, `predict`, `retrain`, ...).

## Documentation

- [docs/architecture.md](docs/architecture.md): data sources, warehouse and dbt models, the ML model, API endpoints, natural-language querying
- [docs/running.md](docs/running.md): setup, pipeline commands, Airflow scheduling, configuration, troubleshooting

## Repository layout

| Path | What it is |
| --- | --- |
| `pipeline.py` | CLI for every pipeline step (used by Airflow) |
| `config.py` | Shared settings: `DATABASE_URL`, `FPL_SEASON` |
| `fpl.py`, `fpl_getters.py`, `fpl_parsers.py` | FPL API extraction |
| `understat.py`, `fbref.py` | Understat and FBref extraction |
| `load_csv.py`, `load_vaastav.py` | Load CSVs into raw Postgres tables |
| `football_dbt/` | dbt project: staging, intermediate and mart models, tests |
| `ml.py` | Points predictor: training, prediction, evaluation, calibration |
| `models/points_predictor.joblib` | Trained model |
| `api.py` | FastAPI service |
| `nl_query.py` | Natural-language to SQL with Claude, plus SQL safety checks |
| `app.py` | Streamlit app |
| `lineage.py` | Column lineage CLI for the dbt models |
| `airflow/` | Docker Compose, image and DAGs for scheduling |
