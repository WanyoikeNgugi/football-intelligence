# Running the project

## Prerequisites

- Docker Desktop
- Python 3.13 and [uv](https://docs.astral.sh/uv/)
- [Git LFS](https://git-lfs.com/) (`git lfs install` once): the trained model in `models/` is stored in LFS. Without it a clone gets a small pointer file and loading the model fails
- An Anthropic API key (natural-language queries only)

## 1. Set up

```bash
git clone https://github.com/WanyoikeNgugi/football-intelligence.git
cd football-intelligence
uv sync                                   # creates .venv
echo ANTHROPIC_API_KEY=sk-ant-... > .env  # .env is git-ignored
```

Create the database container once:

```bash
docker run -d --name football-db -p 5432:5432 \
  -e POSTGRES_USER=football -e POSTGRES_PASSWORD=football \
  -e POSTGRES_DB=football_db postgres:15
```

Afterwards `docker start football-db` is enough. Natural-language queries need the read-only role:

```sql
CREATE ROLE football_ro LOGIN PASSWORD 'football_ro';
```

## 2. First load

```bash
uv run python load_vaastav.py           # historical seasons; needs the Vaastav clone at VAASTAV_DIR
uv run python pipeline.py extract-fpl   # current season from the FPL API
uv run python pipeline.py load-fpl
cd football_dbt && uv run dbt build --profiles-dir . && cd ..
uv run python pipeline.py predict --gw <last finished gameweek>
```

## 3. Pipeline steps

`pipeline.py` exposes every step; each Airflow task runs one of them.

| Command | What it does |
| --- | --- |
| `check-gw [--force]` | Prints the newest finalised gameweek if unprocessed; exits 99 if none |
| `extract-fpl` | Players, teams, fixtures and per-gameweek stats from the FPL API |
| `extract-understat` | Current-season Understat data |
| `extract-fbref` | FBref stats, only with `FBREF_ENABLED=true` |
| `load-fpl` | FPL CSVs into raw tables |
| `load-stats` | Understat and FBref CSVs; a missing file keeps the old data |
| `predict [--gw N]` | Scores earlier predictions, saves new ones as of GW N |
| `retrain` | Retrains and recalibrates the model |
| `mark-gw N` | Records GW N as processed |

## 4. Apps

```bash
uv run uvicorn api:app --port 8000   # API docs at http://localhost:8000/docs
uv run streamlit run app.py          # http://localhost:8501
```

Both read configuration once at startup: restart them after changing `.env`. After a pipeline run, `POST /predict/refresh` makes the API serve the new predictions.

## Scheduling with Airflow

```bash
cd airflow
docker compose up -d --build   # UI at http://localhost:8080
docker compose down            # stop
```

New DAGs start paused: unpause them in the UI. The UI has no login and listens only on `127.0.0.1`.

```mermaid
flowchart TD
    C[check_new_gameweek<br/>every 2 hours] -->|exit 99: skip run| X((skipped))
    C --> EF[extract_fpl]
    C --> EU[extract_understat<br/>optional]
    C --> EB[extract_fbref<br/>optional, off by default]
    EF --> LF[load_fpl]
    EU & EB --> LS[load_stats<br/>runs even if they fail]
    LF & LS --> D[dbt_build]
    D --> P[predict]
    P --> M[mark_gameweek_processed]
```

| DAG | Schedule (UTC) | Does |
| --- | --- | --- |
| `fpl_gameweek_pipeline` | `0 */2 * * *` | The flow above, when a new gameweek is finalised |
| `fpl_weekly_retrain` | `0 6 * * 1` (Mondays 06:00) | `pipeline.py retrain` |

- **Detection:** `check_new_gameweek` takes the newest FPL gameweek marked `finished` and `data_checked`, and compares it with `pipeline_runs`. The gameweek number is passed to `predict` and `mark_gameweek_processed`.
- **Failures:** tasks retry twice, 10 minutes apart (optional extracts once). Runs never overlap and missed intervals are not back-filled. A failed run is not recorded, so the next check retries the gameweek.
- **Containers:** LocalExecutor with its own metadata Postgres. Project packages live in a separate venv in the image (`/opt/project-venv`). The repo is mounted at `/opt/project`, so code and DAG changes need no rebuild; dependency changes need `docker compose build`.

## Configuration

| Variable | Default | Used by |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://football:football@localhost:5432/football_db` | Python scripts (`config.py`) |
| `FPL_SEASON` | `2026-27` | Output folders, Understat/FBref season, prediction labels |
| `FBREF_ENABLED` | `false` | `extract-fbref` |
| `DBT_HOST`, `DBT_PORT`, `DBT_USER`, `DBT_PASSWORD`, `DBT_DBNAME` | local database | `football_dbt/profiles.yml` |
| `ANTHROPIC_API_KEY` | none, in `.env` | `nl_query.py` |
| `AIRFLOW_JWT_SECRET` | local placeholder | `airflow/docker-compose.yml` |

Inside Airflow, `DATABASE_URL` and `DBT_HOST` point at `host.docker.internal`.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `connection refused` on 5432 | `football-db` is stopped | `docker start football-db` |
| Streamlit: invalid API key after changing it | `.env` is read at startup | Restart Streamlit |
| Anthropic 404 `model ... was not found` | Model ID retired | Update the model in `nl_query.py` |
| `permission denied for view stg_...` | View rebuilt without a grant | Add it to the grant post-hooks in `dbt_project.yml`, then `dbt run` it |
| API shows old predictions | Cached in memory | `POST /predict/refresh` |
| `extract_understat` JSON error | Understat maintenance page | Wait; old data is kept |
| `extract_fbref` download error | Cloudflare bot check | Keep `FBREF_ENABLED=false` |
| git `unable to unlink` | OneDrive or the editor locks the file | Pause OneDrive sync and retry |
| Airflow run skipped | No new finalised gameweek | Expected; `check-gw --force` to override |

Check recent runs with `select * from pipeline_runs order by processed_at desc;`.

## Known limitations

- Training uses fixed past seasons (2022-23 to 2025-26), so weekly retraining mostly updates calibration. Add each season once it ends (see [architecture.md](architecture.md#data-sources)).
- Gameweek files include partial rows for the gameweek in progress, so marts show live totals between runs.
- FBref data is frozen at its last successful scrape.
