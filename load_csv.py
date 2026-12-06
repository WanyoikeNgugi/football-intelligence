import os

import pandas as pd
from sqlalchemy import create_engine, inspect, text

from config import DB_URL, FPL_DIR, UNDERSTAT_DIR

FBREF_STAT_TYPES = ["standard", "shooting", "misc", "keeper", "playing_time"]


def get_engine():
    return create_engine(DB_URL)


def replace_table(df, table_name, engine):
    """Replace a raw table's contents without breaking the dbt views on it.

    pandas' if_exists="replace" issues a plain DROP TABLE, which Postgres
    refuses while stg_* views depend on the table. Instead the data goes into
    a scratch table first, then in one transaction:
      - same columns as before -> truncate + insert, views stay in place
      - columns changed        -> drop ... cascade + rename; the views are
                                  recreated by the dbt build that follows
    """
    scratch = f"{table_name}__load"
    df.to_sql(scratch, engine, if_exists="replace", index=False)

    with engine.begin() as conn:
        insp = inspect(conn)
        new_cols = [c["name"] for c in insp.get_columns(scratch)]
        old_cols = (
            [c["name"] for c in insp.get_columns(table_name)]
            if insp.has_table(table_name)
            else None
        )

        if old_cols is not None and set(old_cols) == set(new_cols):
            cols = ", ".join(f'"{c}"' for c in new_cols)
            try:
                with conn.begin_nested():
                    conn.execute(text(f'truncate table "{table_name}"'))
                    conn.execute(
                        text(
                            f'insert into "{table_name}" ({cols}) '
                            f'select {cols} from "{scratch}"'
                        )
                    )
                conn.execute(text(f'drop table "{scratch}"'))
                return
            except Exception as e:  # column types changed: fall through
                print(f"{table_name}: in-place reload failed ({e}); recreating")

        conn.execute(text(f'drop table if exists "{table_name}" cascade'))
        conn.execute(text(f'alter table "{scratch}" rename to "{table_name}"'))


def load_csv(filepath, table_name, engine, required=True):
    """Load one CSV into a raw table. A missing optional file keeps the
    table's current data; any other failure raises."""
    if not os.path.exists(filepath):
        if required:
            raise FileNotFoundError(filepath)
        print(f"{table_name}: {filepath} not found, keeping existing data")
        return
    df = pd.read_csv(filepath)
    replace_table(df, table_name, engine)
    print(f"{table_name} loaded successfully — {len(df)} rows")


def load_fpl(engine=None):
    engine = engine or get_engine()
    print("Loading FPL data...")
    load_csv(f"{FPL_DIR}/players/players_raw.csv", "fpl_players_raw", engine)
    load_csv(f"{FPL_DIR}/players/cleaned_players.csv", "fpl_cleaned_players", engine)
    load_csv(f"{FPL_DIR}/fixtures/fixtures.csv", "fpl_fixtures", engine)
    load_csv(f"{FPL_DIR}/teams/teams.csv", "fpl_teams", engine)
    load_csv(
        f"{FPL_DIR}/managers/top_managers.csv", "fpl_managers", engine, required=False
    )

    print("Loading GW data...")
    gw_dir = f"{FPL_DIR}/gws"
    gw_dfs = [
        pd.read_csv(os.path.join(gw_dir, f))
        for f in sorted(os.listdir(gw_dir))
        if f.startswith("gw_") and f.endswith(".csv")
    ]
    if not gw_dfs:
        raise FileNotFoundError(f"no gw_*.csv files in {gw_dir}")
    combined_gw = pd.concat(gw_dfs, ignore_index=True)
    replace_table(combined_gw, "fpl_gw", engine)
    print(f"fpl_gw loaded — {len(combined_gw)} rows")


def load_stats(engine=None):
    """Understat + FBref. Optional: a source that failed to extract leaves
    its previous data in place."""
    engine = engine or get_engine()
    load_csv(
        f"{UNDERSTAT_DIR}/players/players.csv",
        "understat_players",
        engine,
        required=False,
    )
    for stat_type in FBREF_STAT_TYPES:
        load_csv(
            f"{FPL_DIR}/fbref/{stat_type}.csv",
            f"fbref_{stat_type}",
            engine,
            required=False,
        )


def run_load():
    engine = get_engine()
    load_fpl(engine)
    load_stats(engine)


if __name__ == "__main__":
    run_load()
