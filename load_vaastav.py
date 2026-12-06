"""One-off load of past FPL seasons from a local clone of the Vaastav archive
(https://github.com/vaastav/Fantasy-Premier-League).

Run `git pull` in the clone, add the new season to SEASONS, then run this and
`dbt build`. Each table is replaced as a whole; a failure raises rather than
leaving a half-loaded table.
"""

import os

import pandas as pd

from load_csv import get_engine, replace_table

VAASTAV_DIR = os.environ.get(
    "VAASTAV_DIR", r"C:\Users\Dell\Fantasy-Premier-League\data"
)
SEASONS = [
    "2016-17",
    "2017-18",
    "2018-19",
    "2019-20",
    "2020-21",
    "2021-22",
    "2022-23",
    "2023-24",
    "2024-25",
    "2025-26",
]

# relative path of each file within a season folder -> raw table
FILES = {
    os.path.join("gws", "merged_gw.csv"): "vaastav_merged_gw",
    "players_raw.csv": "vaastav_players_raw",
    "fixtures.csv": "vaastav_fixtures",
}


def load_table(relpath, table, engine):
    frames = []
    for season in SEASONS:
        path = os.path.join(VAASTAV_DIR, season, relpath)
        if not os.path.exists(path) and table == "vaastav_fixtures":
            # the archive has no fixtures for 2016-17 and 2017-18
            print(f"{table}: {season} has no {relpath}, skipping")
            continue
        df = pd.read_csv(path, encoding="latin-1")
        df["season"] = season
        frames.append(df)
        print(f"{table}: {season} read, {len(df)} rows")

    # seasons differ in columns (e.g. 2025-26 adds defensive contributions);
    # concat fills the gaps with nulls
    combined = pd.concat(frames, ignore_index=True)
    replace_table(combined, table, engine)
    print(f"{table} loaded, {len(combined)} rows")


def run_load():
    engine = get_engine()
    for relpath, table in FILES.items():
        load_table(relpath, table, engine)


if __name__ == "__main__":
    run_load()
