# etl/process_to_marts.py
import argparse
import logging
import os

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sqlalchemy import TIMESTAMP, Date, text

try:
    from dotenv import load_dotenv

    load_dotenv(override=False)
except ImportError:
    pass

from utils import get_pg_engine, get_s3_fs

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("etl.process")

BUCKET = os.getenv("MINIO_BUCKET", "datalake")
MART_SCHEMA = "marts"

IQR_MULTIPLIER = 1.5
ISOLATION_CONTAMINATION = 0.1
ZSCORE_THRESHOLD = 3.0
ROLLING_WINDOW_DAYS = 7
RANDOM_SEED = 42
HOURS_PER_DAY = 24
AUGMENT_DAYS = [f"2025-09-{d}" for d in range(25, 31)]

WEATHER_CATEGORY = {
    "clear": "good",
    "cloudy": "good",
    "rain": "bad",
    "fog": "bad",
    "snow": "severe",
}

MART_NAMES = [
    "mart_production",
    "mart_wells_kpi",
    "mart_telemetry_daily",
    "mart_pump_health",
    "mart_logistics",
]


def _read_raw(fs, table):
    return pd.read_parquet(f"{BUCKET}/raw/{table}/", filesystem=fs)


def _read_reference(fs, table):
    df = _read_raw(fs, table)
    if "snapshot_date" in df.columns:
        df["snapshot_date"] = df["snapshot_date"].astype(str)
        latest = df["snapshot_date"].max()
        df = df[df["snapshot_date"] == latest].drop(columns=["snapshot_date"])
    return df.reset_index(drop=True)


def _drop_partition_cols(df):
    return df.drop(columns=[c for c in ("year", "month", "day") if c in df.columns])


def _write_processed(fs, df, dataset):
    df.to_parquet(
        f"{BUCKET}/processed/{dataset}/data.parquet",
        engine="pyarrow",
        filesystem=fs,
        index=False,
    )


def _write_processed_partitioned(fs, df, dataset):
    base = f"{BUCKET}/processed/{dataset}"
    if fs.exists(base):
        fs.rm(base, recursive=True)
    out = df.copy()
    moment = pd.to_datetime(out["timestamp"])
    out["year"] = moment.dt.year.astype(str)
    out["month"] = moment.dt.month.map(lambda m: f"{m:02d}")
    out["day"] = moment.dt.day.map(lambda d: f"{d:02d}")
    out.to_parquet(
        base,
        engine="pyarrow",
        partition_cols=["year", "month", "day"],
        filesystem=fs,
        index=False,
    )


def _write_mart(engine, df, name, dtype=None, post_sql=()):
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MART_SCHEMA}"))
        df.to_sql(
            name,
            conn,
            schema=MART_SCHEMA,
            if_exists="replace",
            index=False,
            method="multi",
            chunksize=1000,
            dtype=dtype or {},
        )
        for stmt in post_sql:
            conn.execute(text(stmt))
    logger.info("%s.%s: written %d rows", MART_SCHEMA, name, len(df))


def _filter_oil_outliers(df, active_mask):
    keep = ~active_mask
    for _, grp in df[active_mask].groupby("well_id"):
        q1 = grp["oil_ton"].quantile(0.25)
        q3 = grp["oil_ton"].quantile(0.75)
        iqr = q3 - q1
        low = q1 - IQR_MULTIPLIER * iqr
        high = q3 + IQR_MULTIPLIER * iqr
        keep.loc[grp.index] = grp["oil_ton"].between(low, high)
    return df[keep].reset_index(drop=True)


def build_production(fs):
    prod = _drop_partition_cols(_read_raw(fs, "production"))
    wells = _read_reference(fs, "wells")[
        ["well_id", "name", "field_name", "region", "status"]
    ]
    df = prod.merge(wells, on="well_id", how="left").rename(columns={"name": "well_name"})
    df["date"] = pd.to_datetime(df["date"])

    active = df["status"] != "suspended"
    for col in ("temperature", "pressure"):
        # suspended wells keep NULL temp/pressure (legit downtime, not a gap);
        # active wells fall back to per-well median
        med_map = df[active].groupby("well_id")[col].median()
        fill = df["well_id"].map(med_map)
        gap = active & df[col].isna()
        df.loc[gap, col] = fill[gap]

    df = _filter_oil_outliers(df, active)
    df = df.sort_values(["well_id", "date"]).reset_index(drop=True)

    df["avg_pressure_7d"] = df.groupby("well_id")["pressure"].transform(
        lambda s: s.rolling(ROLLING_WINDOW_DAYS, min_periods=1).mean()
    )
    df["avg_temperature_7d"] = df.groupby("well_id")["temperature"].transform(
        lambda s: s.rolling(ROLLING_WINDOW_DAYS, min_periods=1).mean()
    )
    df["downtime_ratio"] = df["downtime_hours"] / HOURS_PER_DAY
    df["is_active"] = df["status"] == "active"

    cols = [
        "date", "well_id", "well_name", "field_name", "region", "status",
        "oil_ton", "gas_m3", "water_m3", "energy_kwh", "downtime_hours",
        "downtime_ratio", "temperature", "pressure", "avg_pressure_7d",
        "avg_temperature_7d", "is_active",
    ]
    return df[cols]


def build_wells_kpi(prod):
    grouped = prod.groupby(
        ["well_id", "well_name", "field_name", "region", "status"], dropna=False
    )
    kpi = grouped.agg(
        avg_oil_ton=("oil_ton", "mean"),
        total_oil_ton=("oil_ton", "sum"),
        avg_pressure=("pressure", "mean"),
        avg_temperature=("temperature", "mean"),
        downtime_sum=("downtime_hours", "sum"),
        n_days=("date", "count"),
        days_active=("oil_ton", lambda s: int((s > 0).sum())),
    ).reset_index()
    kpi["downtime_pct"] = kpi["downtime_sum"] / (kpi["n_days"] * HOURS_PER_DAY) * 100
    kpi["rank_by_oil"] = kpi["avg_oil_ton"].rank(method="dense", ascending=False).astype(int)
    cols = [
        "well_id", "well_name", "field_name", "region", "status", "avg_oil_ton",
        "total_oil_ton", "avg_pressure", "avg_temperature", "downtime_pct",
        "days_active", "rank_by_oil",
    ]
    return kpi[cols]


def build_telemetry_daily(fs):
    telemetry_cols = [
        "well_id", "timestamp", "pump_speed_rpm", "pump_current", "pressure_in",
        "pressure_out", "temperature", "vibration", "oil_flow_rate",
    ]
    real = _drop_partition_cols(_read_raw(fs, "well_telemetry"))
    real["timestamp"] = pd.to_datetime(real["timestamp"])

    prod = _drop_partition_cols(_read_raw(fs, "production"))
    prod["date"] = pd.to_datetime(prod["date"])
    status = _read_reference(fs, "wells")[["well_id", "status"]]
    prod = prod.merge(status, on="well_id", how="left")
    prod_active = prod[prod["status"] == "active"].sort_values(["well_id", "date"])

    existing = set(zip(real["well_id"], real["timestamp"].dt.normalize()))
    rng = np.random.default_rng(RANDOM_SEED)
    synth_blocks = []
    for _, row in prod_active.iterrows():
        day = row["date"].normalize()
        if (row["well_id"], day) in existing:
            continue
        hours = pd.date_range(day, periods=HOURS_PER_DAY, freq="h")
        n = HOURS_PER_DAY
        synth_blocks.append(
            pd.DataFrame(
                {
                    "well_id": row["well_id"],
                    "timestamp": hours,
                    "pump_speed_rpm": 1470 + rng.normal(0, 5, n),
                    "pump_current": 58 + rng.normal(0, 0.5, n),
                    "pressure_in": row["pressure"] - 27 + rng.normal(0, 0.5, n),
                    "pressure_out": row["pressure"] + 2 + rng.normal(0, 0.3, n),
                    "temperature": row["temperature"] + rng.normal(0, 0.3, n),
                    "vibration": 1.5 + rng.normal(0, 0.15, n),
                    "oil_flow_rate": row["oil_ton"] / HOURS_PER_DAY + rng.normal(0, 0.1, n),
                }
            )
        )

    synth = (
        pd.concat(synth_blocks, ignore_index=True)
        if synth_blocks
        else pd.DataFrame(columns=telemetry_cols)
    )
    real_part = real[telemetry_cols].copy()
    real_part["is_real"] = True
    synth["is_real"] = False
    extended = pd.concat([real_part, synth], ignore_index=True)
    extended = extended.sort_values(
        ["well_id", "timestamp", "is_real"], ascending=[True, True, False]
    )
    extended = (
        extended.drop_duplicates(["well_id", "timestamp"], keep="first")
        .drop(columns="is_real")
        .sort_values(["well_id", "timestamp"])
        .reset_index(drop=True)
    )

    _write_processed_partitioned(fs, extended, "well_telemetry_extended")

    extended["date"] = extended["timestamp"].dt.normalize()
    daily = extended.groupby(["well_id", "date"]).agg(
        avg_pump_speed=("pump_speed_rpm", "mean"),
        avg_pump_current=("pump_current", "mean"),
        avg_pressure_in=("pressure_in", "mean"),
        avg_pressure_out=("pressure_out", "mean"),
        avg_temperature=("temperature", "mean"),
        avg_vibration=("vibration", "mean"),
        sum_oil_flow_rate=("oil_flow_rate", "sum"),
        hours_with_data=("timestamp", "count"),
    ).reset_index()
    cols = [
        "date", "well_id", "avg_pump_speed", "avg_pump_current", "avg_pressure_in",
        "avg_pressure_out", "avg_temperature", "avg_vibration", "sum_oil_flow_rate",
        "hours_with_data",
    ]
    return daily[cols]


def _augment_normal(sensors, metrics):
    rng = np.random.default_rng(RANDOM_SEED)
    first_day = sensors["timestamp"].dt.normalize().min()
    base = sensors[sensors["timestamp"].dt.normalize() == first_day]
    blocks = []
    for pump_id, grp in base.groupby("pump_id"):
        med = {m: grp[m].median() for m in metrics}
        std = {m: (grp[m].std() or 1.0) for m in metrics}
        for day in AUGMENT_DAYS:
            hours = pd.date_range(pd.Timestamp(day), periods=HOURS_PER_DAY, freq="h")
            block = {"pump_id": pump_id, "timestamp": hours}
            for m in metrics:
                block[m] = med[m] + rng.normal(0, std[m] * 0.5, HOURS_PER_DAY)
            blocks.append(pd.DataFrame(block))
    return pd.concat(blocks, ignore_index=True)


def _hours_to_failure(data, failures):
    fail_map = failures.groupby("pump_id")["failure_date"].apply(list).to_dict()
    result = []
    for pump_id, ts in zip(data["pump_id"], data["timestamp"]):
        ahead = [
            (fd - ts).total_seconds() / 3600
            for fd in fail_map.get(pump_id, [])
            if fd >= ts
        ]
        result.append(min(ahead) if ahead else np.nan)
    return result


def build_pump_health(fs):
    metrics = ["temperature", "vibration", "current", "rpm", "pressure"]
    z_metrics = ["temperature", "vibration", "current", "rpm"]

    sensors = _drop_partition_cols(_read_raw(fs, "pump_sensors"))
    sensors["timestamp"] = pd.to_datetime(sensors["timestamp"])
    pumps = _read_reference(fs, "pumps")[["pump_id", "well_id"]]
    failures = _drop_partition_cols(_read_raw(fs, "pump_failures"))
    failures["failure_date"] = pd.to_datetime(failures["failure_date"])

    augmented = _augment_normal(sensors, metrics)
    data = (
        pd.concat([sensors[["pump_id", "timestamp"] + metrics], augmented], ignore_index=True)
        .sort_values(["pump_id", "timestamp"])
        .reset_index(drop=True)
    )

    for col in z_metrics:
        grouped = data.groupby("pump_id")[col]
        std = grouped.transform("std").replace(0, np.nan)
        data[f"z_{col}"] = ((data[col] - grouped.transform("mean")) / std).fillna(0.0)

    max_abs_z = data[[f"z_{c}" for c in z_metrics]].abs().max(axis=1)
    iso = IsolationForest(contamination=ISOLATION_CONTAMINATION, random_state=RANDOM_SEED)
    iso_pred = iso.fit_predict(data[z_metrics].to_numpy())
    data["anomaly_flag"] = (max_abs_z > ZSCORE_THRESHOLD) | (iso_pred == -1)

    data = data.merge(pumps, on="pump_id", how="left")
    data["hours_to_failure"] = _hours_to_failure(data, failures)

    cols = [
        "pump_id", "timestamp", "well_id", "temperature", "vibration", "current",
        "rpm", "pressure", "z_temperature", "z_vibration", "z_current", "z_rpm",
        "anomaly_flag", "hours_to_failure",
    ]
    return data[cols]


def build_logistics(fs):
    deliveries = _drop_partition_cols(_read_raw(fs, "deliveries"))
    deliveries["date"] = pd.to_datetime(deliveries["date"])
    drivers = _read_reference(fs, "drivers").rename(
        columns={"name": "driver_name", "experience_years": "driver_experience"}
    )
    vehicles = _read_reference(fs, "vehicles").rename(
        columns={"capacity_ton": "vehicle_capacity"}
    )

    df = deliveries.merge(
        drivers[["driver_id", "driver_name", "driver_experience"]], on="driver_id", how="left"
    ).merge(
        vehicles[["vehicle_id", "vehicle_capacity", "fuel_type"]], on="vehicle_id", how="left"
    )

    for col in ("delivery_id", "cost_usd", "distance_km", "volume_ton"):
        assert df[col].notna().all(), f"unexpected NULL in deliveries.{col}"

    df["cost_per_km"] = df["cost_usd"] / df["distance_km"]
    df["cost_per_ton"] = df["cost_usd"] / df["volume_ton"]
    df["is_delayed"] = df["delay_hours"] > 0
    df["weather_category"] = (
        df["weather_conditions"].str.lower().map(WEATHER_CATEGORY).fillna("good")
    )

    cols = [
        "delivery_id", "date", "source", "destination", "product_type", "volume_ton",
        "cost_usd", "distance_km", "delay_hours", "cost_per_km", "cost_per_ton",
        "is_delayed", "weather_conditions", "weather_category", "driver_id",
        "driver_name", "driver_experience", "vehicle_id", "vehicle_capacity", "fuel_type",
    ]
    return df[cols]


def process_production(engine, fs):
    prod = build_production(fs)
    _write_processed(fs, prod, "mart_production")
    _write_mart(
        engine, prod, "mart_production",
        dtype={"date": Date()},
        post_sql=[
            "ALTER TABLE marts.mart_production ADD PRIMARY KEY (well_id, date)",
            "CREATE INDEX idx_mart_production_date ON marts.mart_production (date)",
        ],
    )
    return prod


def process_wells_kpi(engine, fs, prod=None):
    prod = prod if prod is not None else build_production(fs)
    kpi = build_wells_kpi(prod)
    _write_processed(fs, kpi, "mart_wells_kpi")
    _write_mart(
        engine, kpi, "mart_wells_kpi",
        post_sql=["ALTER TABLE marts.mart_wells_kpi ADD PRIMARY KEY (well_id)"],
    )


def process_telemetry_daily(engine, fs):
    daily = build_telemetry_daily(fs)
    _write_processed(fs, daily, "mart_telemetry_daily")
    _write_mart(
        engine, daily, "mart_telemetry_daily",
        dtype={"date": Date()},
        post_sql=[
            "ALTER TABLE marts.mart_telemetry_daily ADD PRIMARY KEY (well_id, date)",
            "CREATE INDEX idx_mart_telemetry_daily_date ON marts.mart_telemetry_daily (date)",
        ],
    )


def process_pump_health(engine, fs):
    df = build_pump_health(fs)
    _write_processed(fs, df, "mart_pump_health")
    _write_mart(
        engine, df, "mart_pump_health",
        dtype={"timestamp": TIMESTAMP()},
        post_sql=[
            "ALTER TABLE marts.mart_pump_health ADD PRIMARY KEY (pump_id, timestamp)",
            "CREATE INDEX idx_mart_pump_health_pump ON marts.mart_pump_health (pump_id)",
        ],
    )


def process_logistics(engine, fs):
    df = build_logistics(fs)
    _write_processed(fs, df, "mart_logistics")
    _write_mart(
        engine, df, "mart_logistics",
        dtype={"date": Date()},
        post_sql=[
            "ALTER TABLE marts.mart_logistics ADD PRIMARY KEY (delivery_id)",
            "CREATE INDEX idx_mart_logistics_date ON marts.mart_logistics (date)",
        ],
    )


def run(mart):
    engine = get_pg_engine()
    fs = get_s3_fs()
    if mart == "all":
        prod = process_production(engine, fs)
        process_wells_kpi(engine, fs, prod=prod)
        process_telemetry_daily(engine, fs)
        process_pump_health(engine, fs)
        process_logistics(engine, fs)
        return
    dispatch = {
        "mart_production": lambda: process_production(engine, fs),
        "mart_wells_kpi": lambda: process_wells_kpi(engine, fs),
        "mart_telemetry_daily": lambda: process_telemetry_daily(engine, fs),
        "mart_pump_health": lambda: process_pump_health(engine, fs),
        "mart_logistics": lambda: process_logistics(engine, fs),
    }
    dispatch[mart]()


def main():
    parser = argparse.ArgumentParser(description="Build analytical marts from MinIO raw layer")
    parser.add_argument("--mart", required=True, help="mart name or 'all'")
    args = parser.parse_args()
    if args.mart != "all" and args.mart not in MART_NAMES:
        parser.error(f"unknown mart: {args.mart}")
    run(args.mart)


if __name__ == "__main__":
    main()
