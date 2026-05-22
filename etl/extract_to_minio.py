# etl/extract_to_minio.py
import argparse
import logging
import os
from datetime import date, datetime
from decimal import Decimal

import pandas as pd
from sqlalchemy import text

try:
    from dotenv import load_dotenv

    load_dotenv(override=False)
except ImportError:
    pass

from utils import (
    get_last_loaded_ts,
    get_pg_engine,
    get_s3_fs,
    update_last_loaded_ts,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("etl.extract")

BUCKET = os.getenv("MINIO_BUCKET", "datalake")

REFERENCE_TABLES = ["wells", "drivers", "vehicles", "pumps", "oil_stations"]

INCREMENTAL_TABLES = {
    "production": ("date", "date"),
    "well_targets": ("date", "date"),
    "deliveries": ("date", "date"),
    "well_telemetry": ("timestamp", "timestamp"),
    "pump_sensors": ("timestamp", "timestamp"),
    "pump_failures": ("failure_date", "timestamp"),
}

ALL_TABLES = REFERENCE_TABLES + list(INCREMENTAL_TABLES)


def _cast_decimals(df):
    for col in df.columns:
        series = df[col]
        if series.dtype == object:
            non_null = series.dropna()
            if not non_null.empty and isinstance(non_null.iloc[0], Decimal):
                df[col] = pd.to_numeric(series, errors="coerce").astype("float64")
    return df


def _read_table(engine, table, time_col=None, since=None):
    sql = f"SELECT * FROM {table}"
    params = None
    if since is not None:
        sql += f" WHERE {time_col} > :since"
        params = {"since": since}
    with engine.connect() as conn:
        df = pd.read_sql(text(sql), conn, params=params)
    return _cast_decimals(df)


def _delete_prefix(fs, path):
    if fs.exists(path):
        fs.rm(path, recursive=True)


def _write_dataset(df, base_path, partition_cols, fs):
    df.to_parquet(
        base_path,
        engine="pyarrow",
        partition_cols=partition_cols,
        filesystem=fs,
        index=False,
    )


def _extract_reference(engine, fs, table):
    df = _read_table(engine, table)
    snapshot = date.today().isoformat()
    df["snapshot_date"] = snapshot
    base_path = f"{BUCKET}/raw/{table}"
    snapshot_path = f"{base_path}/snapshot_date={snapshot}"
    _delete_prefix(fs, snapshot_path)
    _write_dataset(df, base_path, ["snapshot_date"], fs)
    update_last_loaded_ts(table, datetime.now(), engine=engine)
    logger.info("%s: full refresh, %d rows -> %s", table, len(df), snapshot_path)


def _extract_incremental(engine, fs, table, full):
    time_col, granularity = INCREMENTAL_TABLES[table]
    since = None
    if not full:
        last = get_last_loaded_ts(table, engine=engine)
        if last is not None:
            since = last.date() if granularity == "date" else last

    df = _read_table(engine, table, time_col=time_col, since=since)
    if df.empty:
        logger.info("%s: no new rows (since=%s)", table, since)
        return

    moment = pd.to_datetime(df[time_col])
    df[time_col] = moment
    df["year"] = moment.dt.year.astype(str)
    df["month"] = moment.dt.month.map(lambda m: f"{m:02d}")
    df["day"] = moment.dt.day.map(lambda d: f"{d:02d}")

    base_path = f"{BUCKET}/raw/{table}"
    if full:
        _delete_prefix(fs, base_path)
    _write_dataset(df, base_path, ["year", "month", "day"], fs)

    new_max = moment.max().to_pydatetime()
    update_last_loaded_ts(table, new_max, engine=engine)
    logger.info(
        "%s: %s load, %d rows, %s..%s -> %s",
        table,
        "full" if full else "incremental",
        len(df),
        moment.min(),
        moment.max(),
        base_path,
    )


def extract_table(table, full=False, mode=None, execution_date=None, engine=None, fs=None):
    """Extract one table to the MinIO raw layer.

    mode: 'full' | 'incremental' — alias used by Airflow; overrides `full` when set.
    execution_date is accepted for DAG API symmetry and logging; the incremental
    window itself is driven by etl_state, so reruns for the same date stay idempotent.
    """
    if mode is not None:
        full = mode == "full"
    engine = engine or get_pg_engine()
    fs = fs or get_s3_fs()
    if execution_date is not None:
        logger.info("extract %s (mode=%s, execution_date=%s)",
                    table, mode or ("full" if full else "incremental"), execution_date)
    if table in REFERENCE_TABLES:
        _extract_reference(engine, fs, table)
    elif table in INCREMENTAL_TABLES:
        _extract_incremental(engine, fs, table, full)
    else:
        raise ValueError(f"unknown table: {table}")


def run_extract(table, full=False):
    engine = get_pg_engine()
    fs = get_s3_fs()
    tables = ALL_TABLES if table == "all" else [table]
    for name in tables:
        extract_table(name, full=full, engine=engine, fs=fs)


def main():
    parser = argparse.ArgumentParser(description="Extract Postgres tables to MinIO as parquet")
    parser.add_argument("--table", required=True, help="table name or 'all'")
    parser.add_argument("--full", action="store_true", help="full refresh (overwrite prefix)")
    args = parser.parse_args()
    if args.table != "all" and args.table not in ALL_TABLES:
        parser.error(f"unknown table: {args.table}")
    run_extract(args.table, full=args.full)


if __name__ == "__main__":
    main()
