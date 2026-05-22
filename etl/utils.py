# etl/utils.py
import logging
import os

import s3fs
from sqlalchemy import create_engine, text

logger = logging.getLogger(__name__)

ETL_STATE_DDL = """
CREATE TABLE IF NOT EXISTS etl_state (
    table_name TEXT PRIMARY KEY,
    last_loaded_ts TIMESTAMP NOT NULL,
    updated_at TIMESTAMP DEFAULT NOW()
)
"""


def get_pg_engine():
    host = os.getenv("PG_HOST", "postgres")
    port = os.getenv("PG_PORT", "5432")
    user = os.getenv("PG_USER") or os.environ["POSTGRES_USER"]
    password = os.getenv("PG_PASSWORD") or os.environ["POSTGRES_PASSWORD"]
    database = os.getenv("PG_DB") or os.environ["POSTGRES_DB"]
    url = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{database}"
    return create_engine(url, pool_pre_ping=True)


def get_s3_fs():
    endpoint = os.getenv("MINIO_ENDPOINT", "http://minio:9000")
    key = os.getenv("MINIO_ACCESS_KEY") or os.environ["MINIO_ROOT_USER"]
    secret = os.getenv("MINIO_SECRET_KEY") or os.environ["MINIO_ROOT_PASSWORD"]
    return s3fs.S3FileSystem(
        key=key,
        secret=secret,
        client_kwargs={"endpoint_url": endpoint},
    )


def _ensure_state_table(engine):
    with engine.begin() as conn:
        conn.execute(text(ETL_STATE_DDL))


def get_last_loaded_ts(table, engine=None):
    engine = engine or get_pg_engine()
    _ensure_state_table(engine)
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT last_loaded_ts FROM etl_state WHERE table_name = :t"),
            {"t": table},
        ).fetchone()
    return row[0] if row else None


def update_last_loaded_ts(table, ts, engine=None):
    engine = engine or get_pg_engine()
    _ensure_state_table(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO etl_state (table_name, last_loaded_ts, updated_at)
                VALUES (:t, :ts, NOW())
                ON CONFLICT (table_name)
                DO UPDATE SET last_loaded_ts = EXCLUDED.last_loaded_ts,
                              updated_at = NOW()
                """
            ),
            {"t": table, "ts": ts},
        )
