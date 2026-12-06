from fastapi import FastAPI, HTTPException
from sqlalchemy import create_engine, text
import pandas as pd
import math
from config import DB_URL
from ml import load_model
from datetime import datetime
from nl_query import ask, build_schema_context

engine = create_engine(DB_URL)


def load_latest_predictions():
    """Latest batch the pipeline saved (Airflow's predict step writes them,
    as of the last finished gameweek)."""
    with engine.connect() as conn:
        return pd.read_sql(
            text("""
                select player_id, player_name, player_position, team,
                       made_at_gw as gw, value, predicted_next3
                from model_predictions
                where (season, made_at_gw) = (
                    select season, made_at_gw from model_predictions
                    order by created_at desc limit 1
                )
                order by predicted_next3 desc
            """),
            conn,
        )


artifact = load_model()
PREDICTIONS = load_latest_predictions()
PREDICTIONS_AT = datetime.now()
SCHEMA_CONTEXT = build_schema_context()
app = FastAPI(title="Football Intelligence API", version="1.0.0")


def clean_nan(obj):
    if isinstance(obj, float) and math.isnan(obj):
        return None
    return obj


def df_to_json(df):
    records = df.to_dict(orient="records")
    return [{k: clean_nan(v) for k, v in row.items()} for row in records]


@app.get("/")
def root():
    return {"message": "Football Intelligence API", "version": "1.0.0"}


@app.get("/players")
def get_players(page: int = 1, limit: int = 100):
    offset = (page - 1) * limit
    with engine.connect() as conn:
        df = pd.read_sql(
            text("select * from mart_player_value limit :limit offset :offset"),
            conn,
            params={"limit": limit, "offset": offset},
        )
    return df_to_json(df)


@app.get("/players/search")
def get_player_by_name(name: str):
    with engine.connect() as conn:
        df = pd.read_sql(
            text("select * from mart_player_value where player_name ILIKE :name"),
            conn,
            params={"name": f"%{name}%"},
        )
    if df.empty:
        raise HTTPException(status_code=404, detail="Player not found")
    return df_to_json(df)


@app.get("/players/position/{position}")
def players_position(position: str):
    with engine.connect() as conn:
        df = pd.read_sql(
            text("select * from mart_player_value where player_position = :position"),
            conn,
            params={"position": position.upper()},
        )
    if df.empty:
        raise HTTPException(
            status_code=404, detail=f"No players found for position {position}"
        )
    return df_to_json(df)


@app.get("/players/{player_id}")
def get_player(player_id: int):
    with engine.connect() as conn:
        df = pd.read_sql(
            text("select * from mart_player_value where player_id = :id"),
            conn,
            params={"id": player_id},
        )
    if df.empty:
        raise HTTPException(status_code=404, detail="Player not found")
    return df_to_json(df)[0]


@app.get("/undervalued")
def get_undervalued_players():
    with engine.connect() as conn:
        df = pd.read_sql(
            "select * from mart_player_value where is_undervalued = true order by points_per_million desc",
            conn,
        )
    return df_to_json(df)


@app.get("/historical/{player_name}")
def get_player_historical(player_name: str):
    with engine.connect() as conn:
        df = pd.read_sql(
            text(
                "select * from mart_historical_player_performance where player_name = :player_name"
            ),
            conn,
            params={"player_name": player_name},
        )
    if df.empty:
        raise HTTPException(status_code=404, detail="Player not found")
    return df_to_json(df)


@app.get("/top-players")
def get_top_players(limit: int = 10):
    with engine.connect() as conn:
        df = pd.read_sql(
            text(
                "select * from mart_player_value order by total_points desc limit :limit"
            ),
            conn,
            params={"limit": limit},
        )
    return df_to_json(df)


@app.get("/gw/{gw}")
def get_gameweek(gw: int):
    with engine.connect() as conn:
        df = pd.read_sql(
            text("select * from stg_fpl_gw where gw = :gw"), conn, params={"gw": gw}
        )
    if df.empty:
        raise HTTPException(status_code=404, detail="game week not found")
    return df_to_json(df)


@app.get("/predict/points")
def predict_points(limit: int = 20, position: str | None = None):
    preds = PREDICTIONS

    if position:
        preds = preds[preds["player_position"] == position.upper()]
        if preds.empty:
            raise HTTPException(
                status_code=404, detail=f"No predictions for position {position}"
            )
    return df_to_json(preds.head(limit))


@app.get("/predict/points/{player_id}")
def predict_player_points(player_id: int):
    row = PREDICTIONS[PREDICTIONS["player_id"] == player_id]

    if row.empty:
        raise HTTPException(
            status_code=404,
            detail="Player not found in predictions — may be injured or below the minutes threshold",
        )
    return df_to_json(row)[0]


@app.post("/predict/refresh")
def refresh_predictions():
    """Reload the latest predictions (and model) the pipeline saved."""
    global PREDICTIONS, PREDICTIONS_AT, artifact

    try:
        fresh = load_latest_predictions()
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Refresh failed, serving previous predictions: {e}",
        )
    if fresh.empty:
        raise HTTPException(
            status_code=500,
            detail="No saved predictions found, keeping previous",
        )
    PREDICTIONS = fresh
    PREDICTIONS_AT = datetime.now()
    artifact = load_model()  # pick up a model retrained by Airflow
    return {
        "status": "refreshed",
        "rows": len(PREDICTIONS),
        "gw": int(PREDICTIONS["gw"].iloc[0]),
        "refreshed_at": PREDICTIONS_AT.isoformat(),
        "calibration": artifact.get("calibration"),
    }


@app.get("/model/info")
def model_info():
    return {
        "target": artifact["target"],
        "trained_at": artifact["trained_at"],
        "metrics": artifact["metrics"],
        "features": artifact["features"],
        "predictions_refreshed_at": PREDICTIONS_AT.isoformat(),
        "predictions_rows": len(PREDICTIONS),
    }


@app.get("/ask")
def ask_question(q: str):
    result = ask(q, schema=SCHEMA_CONTEXT, verbose=False)

    if "error" in result:
        raise HTTPException(
            status_code=400,
            detail={"error": result["error"], "sql": result.get("sql")},
        )

    return {
        "question": result["question"],
        "sql": result["sql"],
        "rows": result["rows"],
        "data": df_to_json(result["data"]),
    }
