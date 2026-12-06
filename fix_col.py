"""One-off: rename model_predictions.position -> player_position.

Idempotent; ml.save_predictions also runs this automatically. DB URL comes
from the DATABASE_URL env var (see ml.py).
"""

from sqlalchemy import text

from ml import engine, migrate_model_predictions

with engine.begin() as conn:
    migrate_model_predictions(conn)
    cols = conn.execute(
        text("""
            select column_name from information_schema.columns
            where table_schema = current_schema()
              and table_name = 'model_predictions'
            order by ordinal_position
        """)
    ).fetchall()

print([c[0] for c in cols])
