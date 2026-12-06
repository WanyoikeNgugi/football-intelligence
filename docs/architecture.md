# Architecture

Football Intelligence collects Fantasy Premier League (FPL) and football statistics, models them in a Postgres warehouse with dbt, predicts each player's FPL points over the next three gameweeks, and answers plain-English questions about the data using Claude.

```mermaid
flowchart LR
    subgraph Sources
        FPL[FPL API]
        US[Understat]
        FB[FBref<br/>off: bot check]
        VA[Vaastav archive<br/>2016-17 to 2025-26]
    end

    subgraph Jobs["Python jobs (run by Airflow)"]
        EX[Extractors<br/>fpl, understat, fbref]
        LD[load_csv.py]
        DBT[dbt build]
        ML[ml.py]
    end

    subgraph DB["Postgres: football_db"]
        RAW[(Raw tables)]
        MOD[(dbt models<br/>staging, marts)]
        PRED[(model_predictions)]
        RUNS[(pipeline_runs)]
    end

    subgraph Serving
        API[FastAPI :8000]
        NLQ[NL query<br/>SQL via Claude]
        ST[Streamlit :8501]
    end

    FPL & US & FB --> EX
    VA -->|load_vaastav.py, one-off| RAW
    EX -->|CSV files in data/| LD --> RAW
    RAW --> DBT --> MOD
    MOD --> ML --> PRED
    MOD & PRED --> API
    MOD --> NLQ --> ST
```

## Data sources

| Source | Script | What it provides | Raw tables | Refresh | Status |
| --- | --- | --- | --- | --- | --- |
| FPL API | `fpl.py`, `fpl_getters.py`, `fpl_parsers.py` | Players, prices, teams, fixtures, per-gameweek stats, expected points | `fpl_players_raw`, `fpl_cleaned_players`, `fpl_gw`, `fpl_teams`, `fpl_fixtures` | Each finished gameweek | Working |
| Understat | `understat.py` | xG and xA per player; FPL ID matching | `understat_players` | Each finished gameweek | Site down for maintenance; previous data kept |
| FBref via `soccerdata` | `fbref.py` | Standard, shooting, misc, keeper and playing-time stats | `fbref_*` | Off unless `FBREF_ENABLED=true` | Blocked by a Cloudflare bot check |
| Vaastav FPL archive | `load_vaastav.py` | Gameweeks, players and fixtures, 2016-17 to 2025-26 | `vaastav_merged_gw`, `vaastav_players_raw`, `vaastav_fixtures` | Once per finished season | Loaded |

Scraped CSVs land in `data/<source>/<season start year>/` (for example `data/FPL/2026/`). The `data/` folder is not tracked in git. `load_vaastav.py` reads a local clone of the archive at `VAASTAV_DIR`. To add a finished season: `git pull` the clone, add the season to `SEASONS` in `load_vaastav.py` and `TRAIN_SEASONS` in `ml.py`, run `load_vaastav.py`, `dbt build`, then `pipeline.py retrain`.

## Warehouse and dbt

One PostgreSQL 15 database, `football_db` (schema `public`), runs in the Docker container `football-db` on port 5432. The dbt project in `football_dbt/` has three layers:

| Layer | Materialised as | Models | Purpose |
| --- | --- | --- | --- |
| Staging | Views | `stg_fpl_gw`, `stg_fpl_players`, `stg_fpl_teams`, `stg_understat_players`, `stg_fbref_standard`, `stg_vaastav_gw`, `stg_vaastav_players`, `stg_vaastav_fixtures` | Rename and type raw columns; position IDs to GKP/DEF/MID/FWD; price = `now_cost / 10` |
| Intermediate | Views | `int_manager_picks`, `int_player_performance`, `int_vaastav_player_history` | Join gameweek rows to players and teams; per-season history |
| Marts | Tables | `mart_player_points`, `mart_player_value`, `mart_historical_player_performance` | One row per player for the season, value metrics, career stats |

- `mart_player_points`: season totals, per-gameweek averages and home/away splits. Team, position and price come from the latest gameweek, so a mid-season transfer stays one row.
- `mart_player_value`: points per million, an `is_undervalued` flag.
- `mart_historical_player_performance`: the current season joined to career averages by player name.

**Tests:** 30 schema tests run with every `dbt build`.

**Permissions:** the read-only role `football_ro` can select only the three marts plus `stg_fpl_gw`, `stg_vaastav_gw` and `stg_fpl_teams`. Post-hooks in `dbt_project.yml` re-grant this after each build, because rebuilding a view drops its grants. Keep that list in step with `ALLOWED_MODELS` in `nl_query.py`.

**Raw reloads:** `load_csv.replace_table()` writes to a scratch table, then truncates and inserts in one transaction when the columns are unchanged, so dependent views survive. If the columns changed, it drops the table with `cascade` and the next `dbt build` recreates the views.

**Pipeline tables:** `model_predictions` (ML output) and `pipeline_runs` (season, gameweek, processed time).

## Machine learning

`ml.py` trains a random forest to predict a player's total points over the next three gameweeks (`target_next3`), using the Vaastav seasons in `TRAIN_SEASONS` (2022-23 to 2025-26). The model is saved to `models/points_predictor.joblib`.

**Features (14):** rolling 3-gameweek points, minutes, BPS, ICT index, xG and xA; rolling 5-gameweek points and minutes; price; ownership; home/away; position; opponent goals conceded to date and over the last 5. Rows need 3 prior gameweeks and 15+ average minutes.

1. **Predict:** `predict_next3(as_of_gw=N)` uses `stg_fpl_gw` as of the last finished gameweek and writes rows to `model_predictions` covering N+1 to N+3.
2. **Evaluate:** once N+3 is played, `evaluate_predictions()` fills `actual_next3`. Blank gameweeks count as 0; both double-gameweek fixtures count.
3. **Calibrate:** with 500+ scored rows, `compute_calibration()` stores a scaling factor in the model file.
4. **Retrain:** weekly. Training data is fixed history, so mostly the calibration changes.

**Accuracy:** training first fits on every season but the last and scores the last one (2025-26), which gives an out-of-sample MAE of 4.58 points over three gameweeks (R² 0.10), against 5.73 for predicting three times the 3-gameweek rolling average. The final model is then refit on all four seasons. These holdout metrics are stored in the model file and served by `/model/info`; live accuracy comes from `performance_summary()` on scored predictions.

## Serving

### FastAPI (`api.py`)

| Method | Endpoint | Returns |
| --- | --- | --- |
| GET | `/players?page=&limit=` | Paged rows from `mart_player_value` |
| GET | `/players/search?name=` | Players whose name contains the text |
| GET | `/players/position/{position}` | Players in GKP, DEF, MID or FWD |
| GET | `/players/{player_id}` | One player |
| GET | `/undervalued` | Undervalued players by points per million |
| GET | `/top-players?limit=` | Top players by total points |
| GET | `/historical/{player_name}` | Current season plus career stats |
| GET | `/gw/{gw}` | All player stats for one gameweek |
| GET | `/predict/points?limit=&position=` | Latest saved predictions |
| GET | `/predict/points/{player_id}` | One player's latest prediction |
| POST | `/predict/refresh` | Reload saved predictions and the model |
| GET | `/model/info` | Model features, metrics, training date |
| GET | `/ask?q=` | Answer a plain-English question |

The API serves the predictions the pipeline saved and never computes its own.

### Natural-language queries (`nl_query.py`)

`ask(question)` sends the question and a schema description (built from dbt's `target/manifest.json`) to `claude-sonnet-5-5` at effort `medium`. Claude returns one SELECT or `CANNOT_ANSWER`. The code then rejects anything that is not a single SELECT/WITH statement, contains a forbidden keyword, or reads a table outside the allowlist. The query runs as `football_ro`. Server-side fallbacks retry a declined question on another model; a full refusal is reported as unanswerable.

### Streamlit (`app.py`)

A single page: type a question, see the result table, the generated SQL (in an expander) and, when the result's shape suits it, a Plotly line, bar or scatter chart.

## Scheduling

See [running.md](running.md#scheduling-with-airflow).
