# ml/dataset.py
import os

import pandas as pd
from sqlalchemy import create_engine

FEATURE_COLUMNS = [
    "avg_pump_speed",
    "avg_pump_current",
    "avg_pressure_in",
    "avg_pressure_out",
    "avg_temperature",
    "avg_vibration",
    "hours_with_data",
    "downtime_ratio",
    "downtime_hours",
]
TARGET_COLUMN = "daily_oil_ton"
CONTEXT_COLUMNS = ["well_id", "date"]


def get_engine():
    host = os.getenv("PG_HOST", "postgres")
    port = os.getenv("PG_PORT", "5432")
    user = os.getenv("PG_USER") or os.environ["POSTGRES_USER"]
    password = os.getenv("PG_PASSWORD") or os.environ["POSTGRES_PASSWORD"]
    database = os.getenv("PG_DB") or os.environ["POSTGRES_DB"]
    url = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{database}"
    return create_engine(url, pool_pre_ping=True)


def build_training_dataset(engine):
    """Inner-join daily telemetry features with oil targets, enrich with downtime.

    Telemetry exists only for active wells (1, 2, 3, 5); targets cover those
    wells for the whole October. Production rows can be missing for individual
    days dropped by upstream outlier filtering, so downtime features are joined
    with a left merge and the gaps are treated as zero downtime.
    """
    telemetry = pd.read_sql(
        "SELECT well_id, date, avg_pump_speed, avg_pump_current, avg_pressure_in, "
        "avg_pressure_out, avg_temperature, avg_vibration, sum_oil_flow_rate, "
        "hours_with_data FROM marts.mart_telemetry_daily",
        engine,
    )
    targets = pd.read_sql(
        "SELECT well_id, date, daily_oil_ton FROM public.well_targets",
        engine,
    )
    production = pd.read_sql(
        "SELECT well_id, date, downtime_ratio, downtime_hours FROM marts.mart_production",
        engine,
    )
    for frame in (telemetry, targets, production):
        frame["date"] = pd.to_datetime(frame["date"])

    df = telemetry.merge(targets, on=CONTEXT_COLUMNS, how="inner")
    df = df.merge(production, on=CONTEXT_COLUMNS, how="left")
    df["downtime_ratio"] = df["downtime_ratio"].fillna(0.0)
    df["downtime_hours"] = df["downtime_hours"].fillna(0.0)

    df = df[CONTEXT_COLUMNS + FEATURE_COLUMNS + [TARGET_COLUMN]]
    df = df.sort_values(CONTEXT_COLUMNS).reset_index(drop=True)

    assert not df[FEATURE_COLUMNS + [TARGET_COLUMN]].isna().any().any(), "dataset contains NaN"
    return df
