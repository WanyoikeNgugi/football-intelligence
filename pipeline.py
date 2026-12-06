"""Pipeline steps as a CLI, so Airflow tasks (and you, locally) run the same code.

    python pipeline.py check-gw          exit 0 + print GW if a new one finished,
                                         exit 99 (Airflow: skip) if not
    python pipeline.py extract-fpl
    python pipeline.py extract-understat
    python pipeline.py extract-fbref
    python pipeline.py load-fpl
    python pipeline.py load-stats
    python pipeline.py predict [--gw N]  score old predictions, save new ones
    python pipeline.py retrain           retrain + recalibrate the model
    python pipeline.py mark-gw <gw>      record <gw> as processed

Season and database come from FPL_SEASON / DATABASE_URL (see config.py).
"""

import argparse
import os
import sys
from pathlib import Path

# all data/ and models/ paths in the scripts are relative to the repo root
os.chdir(Path(__file__).resolve().parent)

from sqlalchemy import text  # noqa: E402

from config import FPL_DIR, SEASON, SEASON_START  # noqa: E402

SKIP = 99  # BashOperator's default skip_on_exit_code
MAX_PLAYER_FAILURE_RATE = 0.05


def _engine():
    from load_csv import get_engine

    return get_engine()


def _ensure_state_table(conn):
    conn.execute(
        text(
            """
            create table if not exists pipeline_runs (
                season text not null,
                gw integer not null,
                processed_at timestamptz not null default now(),
                primary key (season, gw)
            )
            """
        )
    )


def latest_finished_gw(bootstrap):
    """Latest gameweek FPL has finished *and* finalised (bonus points etc.)."""
    done = [e["id"] for e in bootstrap["events"] if e["finished"] and e["data_checked"]]
    return max(done) if done else None


def check_gw(force=False):
    from fpl_getters import fetch_bootstrap

    gw = latest_finished_gw(fetch_bootstrap())
    if gw is None:
        print("no finished gameweek yet", file=sys.stderr)
        return SKIP

    with _engine().begin() as conn:
        _ensure_state_table(conn)
        last = conn.execute(
            text("select max(gw) from pipeline_runs where season = :s"),
            {"s": SEASON},
        ).scalar()

    if not force and last is not None and gw <= last:
        print(f"GW{gw} already processed (last: GW{last})", file=sys.stderr)
        return SKIP

    print(f"new finished gameweek: GW{gw} (last processed: {last})", file=sys.stderr)
    print(gw)  # last stdout line -> Airflow XCom
    return 0


def mark_gw(gw):
    with _engine().begin() as conn:
        _ensure_state_table(conn)
        conn.execute(
            text(
                """
                insert into pipeline_runs (season, gw) values (:s, :gw)
                on conflict (season, gw) do update set processed_at = now()
                """
            ),
            {"s": SEASON, "gw": gw},
        )
    print(f"marked {SEASON} GW{gw} as processed")
    return 0


def extract_fpl():
    from fpl import build_gw_files, run_player_pipeline
    from fpl_getters import fetch_bootstrap, fetch_fixtures
    from fpl_parsers import save_cleaned_players, save_fixtures, save_teams, save_xp

    os.makedirs(FPL_DIR, exist_ok=True)
    bootstrap = fetch_bootstrap()
    players = bootstrap["elements"]

    save_teams(bootstrap["teams"], FPL_DIR)
    save_fixtures(fetch_fixtures(), FPL_DIR)
    failed = run_player_pipeline(players, bootstrap["events"], FPL_DIR)
    build_gw_files(FPL_DIR)
    save_cleaned_players(FPL_DIR)
    save_xp(bootstrap, FPL_DIR)

    rate = len(failed) / len(players)
    print(f"players fetched: {len(players) - len(failed)}/{len(players)}")
    if rate > MAX_PLAYER_FAILURE_RATE:
        print(f"{rate:.1%} of player fetches failed", file=sys.stderr)
        return 1
    return 0


def extract_understat():
    from understat import run_pipeline

    run_pipeline("EPL", SEASON_START, raise_errors=True)
    return 0


def extract_fbref():
    # FBref sits behind a Cloudflare bot check that blocks automated access,
    # so the scheduled run leaves it out (a no-op success, which keeps
    # load_stats running) unless explicitly enabled.
    if os.environ.get("FBREF_ENABLED", "false").lower() != "true":
        print("FBref disabled (set FBREF_ENABLED=true to enable)", file=sys.stderr)
        return 0

    from fbref import run_fbref_pipeline

    run_fbref_pipeline(FPL_DIR)
    return 0


def load_fpl():
    from load_csv import load_fpl as _load

    _load()
    return 0


def load_stats():
    from load_csv import load_stats as _load

    _load()
    return 0


def predict(gw=None):
    import ml

    print("evaluate:", ml.evaluate_predictions())
    artifact = ml.load_model()
    # predict as of the last *finished* gameweek: the GW files also contain
    # partial rows for the gameweek in progress
    preds = ml.predict_next3(artifact, as_of_gw=gw)
    if preds.empty:
        print("no predictions produced", file=sys.stderr)
        return 1
    n = ml.save_predictions(preds, artifact)
    print(f"saved {n} predictions made at GW{int(preds['gw'].iloc[0])}")
    print("summary:", ml.performance_summary())
    return 0


def retrain():
    import ml

    df = ml.build_features(ml.load_gw_data(), for_training=True)
    model, features, medians, metrics = ml.train_gw_predictor(df)
    ml.save_model(model, features, medians, metrics)
    ml.add_calibration_to_artifact()
    print("metrics:", metrics)
    return 0


COMMANDS = {
    "extract-fpl": extract_fpl,
    "extract-understat": extract_understat,
    "extract-fbref": extract_fbref,
    "load-fpl": load_fpl,
    "load-stats": load_stats,
    "retrain": retrain,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    chk = sub.add_parser("check-gw")
    chk.add_argument("--force", action="store_true", help="run even if processed")
    mark = sub.add_parser("mark-gw")
    mark.add_argument("gw", type=int)
    pred = sub.add_parser("predict")
    pred.add_argument("--gw", type=int, help="last finished GW (default: latest)")
    for name in COMMANDS:
        sub.add_parser(name)
    args = parser.parse_args()

    if args.cmd == "check-gw":
        return check_gw(args.force)
    if args.cmd == "mark-gw":
        return mark_gw(args.gw)
    if args.cmd == "predict":
        return predict(args.gw)
    return COMMANDS[args.cmd]()


if __name__ == "__main__":
    sys.exit(main())
