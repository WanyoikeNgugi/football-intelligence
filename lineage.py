"""
Column-level lineage for dbt Core, using sqlglot + the dbt manifest.

Run `dbt compile` (or `dbt docs generate`) first — this reads the
compiled_code that dbt writes into target/manifest.json.

    python lineage.py upstream mart_player_value points_per_million
    python lineage.py downstream stg_fpl_gw total_points
    python lineage.py columns mart_player_value
"""

import argparse
import json
import os
import sys
from functools import lru_cache
from pathlib import Path

from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.lineage import lineage

ROOT = Path(__file__).parent
MANIFEST = Path(
    os.getenv("DBT_MANIFEST", ROOT / "football_dbt" / "target" / "manifest.json")
)
DIALECT = "postgres"


@lru_cache(maxsize=1)
def _load():
    if not MANIFEST.exists():
        sys.exit(f"No manifest at {MANIFEST}. Run `dbt compile` first.")

    with open(MANIFEST) as f:
        manifest = json.load(f)

    models = {}  # model_name -> compiled sql
    sources = {}  # every name the sql might reference it by -> compiled sql

    for node in manifest["nodes"].values():
        if node.get("resource_type") != "model":
            continue
        sql = node.get("compiled_code")
        if not sql:
            continue

        name = node["name"]
        models[name] = sql

        # compiled_code references relations as "schema"."model" or
        # "database"."schema"."model", depending on the adapter, so register
        # every form. exp.expand normalizes these before matching.
        schema, database = node.get("schema"), node.get("database")
        for key in (
            name,
            f"{schema}.{name}" if schema else None,
            f"{database}.{schema}.{name}" if schema and database else None,
        ):
            if key:
                sources[key] = sql

    return models, sources


def load_models():
    """{model_name: compiled_sql} for every model in the manifest."""
    return _load()[0]


def load_sources():
    """Expansion map for sqlglot, keyed by every relation name form."""
    return _load()[1]


def _short(name):
    """'public.stg_fpl_players.price' -> 'stg_fpl_players.price'"""
    parts = [p.strip('"') for p in name.split(".")]
    return ".".join(parts[-2:]) if len(parts) > 1 else parts[0]


def upstream(model, column, max_depth=None):
    """Print the chain of columns that feed `model.column`."""
    models = load_models()
    if model not in models:
        sys.exit(f"Unknown model '{model}'. Known: {', '.join(sorted(models))}")

    try:
        root = lineage(column, models[model], sources=load_sources(), dialect=DIALECT)
    except SqlglotError as e:
        msg = f"Could not trace {model}.{column}: {e}"
        if "Cannot find column" in str(e):
            try:
                cols = lineage(
                    None, models[model], sources=load_sources(), dialect=DIALECT
                )
                msg += f"\n\nColumns in {model}:\n  " + "\n  ".join(sorted(cols))
            except SqlglotError:
                pass
        sys.exit(msg)

    print(f"\nUpstream of {model}.{column}\n")
    _print_tree(root, max_depth=max_depth)


def _print_tree(node, depth=0, max_depth=None, seen=None):
    seen = seen if seen is not None else set()
    if id(node) in seen:
        return
    seen.add(id(node))

    pad = "  " * depth
    arrow = "└─ " if depth else ""
    if isinstance(node.expression, exp.Table):
        print(f"{pad}{arrow}{_short(node.name)}   [raw table {node.expression.name}]")
        return

    expr = node.expression.sql(dialect=DIALECT)
    expr = " ".join(expr.split())
    if len(expr) > 70:
        expr = expr[:67] + "..."

    # a lone `*` child is an unexpanded `select *` — fold the raw table up
    star = [
        c
        for c in node.downstream
        if isinstance(c.expression, exp.Table) and c.name.strip('"') == "*"
    ]
    if star and len(node.downstream) == len(star):
        tables = ", ".join(sorted({c.expression.name for c in star}))
        print(f"{pad}{arrow}{_short(node.name):42} [raw table {tables}]")
        return

    print(f"{pad}{arrow}{_short(node.name):42} {expr}")

    if max_depth is not None and depth >= max_depth:
        return
    for child in node.downstream:
        _print_tree(child, depth + 1, max_depth, seen)


def columns(model):
    """Print every output column of a model with its direct source expression."""
    models = load_models()
    if model not in models:
        sys.exit(f"Unknown model '{model}'. Known: {', '.join(sorted(models))}")

    try:
        nodes = lineage(None, models[model], sources=load_sources(), dialect=DIALECT)
    except SqlglotError as e:
        sys.exit(f"Could not trace columns of '{model}': {e}")
    print(f"\n{model} — {len(nodes)} output columns\n")
    for col, node in nodes.items():
        roots = sorted(_roots(node))
        print(f"  {col:28} <- {', '.join(roots) or '(literal)'}")

    print()


def _roots(node, last_col=None, seen=None):
    """
    Raw {table}.{column} pairs at the bottom of a lineage tree.

    Staging models do `select * from source`, so the leaf node sqlglot
    produces is named `*` — it knows the table but not which column, because
    the star was never expanded. We carry the last named column down with us
    so the root still reads `fpl_players_raw.now_cost` rather than `.*`.
    """
    seen = seen if seen is not None else set()
    key = (id(node), last_col)
    if key in seen:
        return set()
    seen.add(key)

    col = node.name.split(".")[-1].strip('"')
    if col and col != "*":
        last_col = col

    if isinstance(node.expression, exp.Table):
        return {f"{node.expression.name}.{last_col or '*'}"}

    out = set()
    for child in node.downstream:
        out |= _roots(child, last_col, seen)
    return out


def downstream(model, column):
    """
    Find every model+output column whose lineage touches `model.column`.

    This is the impact-analysis direction: 'if I rename this, what breaks?'
    """
    models = load_models()
    if model not in models:
        sys.exit(f"Unknown model '{model}'. Known: {', '.join(sorted(models))}")

    target = (model.lower(), column.lower())
    hits = []
    errors = []

    for name, sql in models.items():
        if name == model:
            continue
        try:
            nodes = lineage(None, sql, sources=load_sources(), dialect=DIALECT)
        except Exception as e:  # sqlglot can also raise on odd SQL
            errors.append((name, str(e).splitlines()[0]))
            continue

        for out_col, node in nodes.items():
            for n in node.walk():
                src = (n.source_name or "").split(".")[-1].strip('"').lower()
                col = n.name.split(".")[-1].strip('"').lower()
                tbl = (
                    n.expression.name.lower()
                    if isinstance(n.expression, exp.Table)
                    else None
                )
                if col == target[1] and target[0] in {src, tbl}:
                    hits.append((name, out_col))
                    break

    print(f"\nDownstream of {model}.{column}\n")
    if not hits:
        print("  nothing references it")
    else:
        width = max(len(m) for m, _ in hits)
        for m, c in sorted(set(hits)):
            print(f"  {m:{width}}  ->  {c}")
        print(
            f"\n  {len(set(hits))} column(s) across {len({m for m, _ in hits})} model(s)"
        )

    if errors:
        print("\n  could not parse:")
        for name, err in errors:
            print(f"    {name}: {err}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    up = sub.add_parser("upstream", help="where does this column come from")
    up.add_argument("model")
    up.add_argument("column")
    up.add_argument("--depth", type=int, default=None)

    down = sub.add_parser("downstream", help="what breaks if I change this column")
    down.add_argument("model")
    down.add_argument("column")

    cols = sub.add_parser("columns", help="all output columns of a model + their roots")
    cols.add_argument("model")

    sub.add_parser("models", help="list models in the manifest")

    args = p.parse_args()

    if args.cmd == "upstream":
        upstream(args.model, args.column, args.depth)
    elif args.cmd == "downstream":
        downstream(args.model, args.column)
    elif args.cmd == "columns":
        columns(args.model)
    elif args.cmd == "models":
        for m in sorted(load_models()):
            print(m)


if __name__ == "__main__":
    main()
