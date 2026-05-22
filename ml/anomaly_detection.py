# ml/anomaly_detection.py
import logging
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sqlalchemy import TIMESTAMP, Boolean, text

from ml.dataset import get_engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("ml.anomaly")

ISO_FEATURES = ["temperature", "vibration", "current", "rpm", "pressure"]
Z_COLUMNS = ["z_temperature", "z_vibration", "z_current", "z_rpm"]
CONTAMINATION = 0.1
N_ESTIMATORS = 200
RANDOM_STATE = 42
MART_SCHEMA = "marts"
MODELS_DIR = Path(__file__).resolve().parent / "models" / "iso_forest"


def _write_mart(engine, df, name, dtype, primary_key):
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MART_SCHEMA}"))
        df.to_sql(name, conn, schema=MART_SCHEMA, if_exists="replace", index=False,
                  method="multi", dtype=dtype)
        conn.execute(text(f"ALTER TABLE {MART_SCHEMA}.{name} ADD PRIMARY KEY ({primary_key})"))


def detect(df):
    df = df.sort_values(["pump_id", "timestamp"]).reset_index(drop=True)
    scores = np.zeros(len(df))
    iso_flag = np.zeros(len(df), dtype=bool)
    models = {}
    for pump_id, grp in df.groupby("pump_id", sort=True):
        model = IsolationForest(
            contamination=CONTAMINATION, n_estimators=N_ESTIMATORS, random_state=RANDOM_STATE
        )
        X = grp[ISO_FEATURES].to_numpy()
        model.fit(X)
        scores[grp.index] = model.decision_function(X)
        iso_flag[grp.index] = model.predict(X) == -1
        models[int(pump_id)] = model
    df["anomaly_score"] = scores
    df["iso_anomaly"] = iso_flag
    return df, models


def run_anomaly_detection(engine=None, save=True):
    engine = engine or get_engine()
    df = pd.read_sql("SELECT * FROM marts.mart_pump_health", engine)
    df["timestamp"] = pd.to_datetime(df["timestamp"])

    df, models = detect(df)
    df["z_max"] = df[Z_COLUMNS].abs().max(axis=1)
    df["anomaly_zscore"] = df["anomaly_flag"].astype(bool)
    df["final_anomaly"] = df["anomaly_zscore"] | df["iso_anomaly"]

    out = df[[
        "pump_id", "timestamp", "well_id", "temperature", "vibration", "current", "rpm",
        "z_max", "anomaly_zscore", "iso_anomaly", "anomaly_score", "final_anomaly",
        "hours_to_failure",
    ]].copy()
    out["pump_id"] = out["pump_id"].astype(int)
    out["well_id"] = out["well_id"].astype(int)

    _write_mart(
        engine, out, "mart_pump_anomalies",
        dtype={"timestamp": TIMESTAMP(), "anomaly_zscore": Boolean(),
               "iso_anomaly": Boolean(), "final_anomaly": Boolean()},
        primary_key="pump_id, timestamp",
    )

    if save:
        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        for pump_id, model in models.items():
            joblib.dump(model, MODELS_DIR / f"pump_{pump_id}.joblib")
        joblib.dump(models, MODELS_DIR / "ensemble.joblib")

    return out, models


def main():
    out, models = run_anomaly_detection()
    logger.info("mart_pump_anomalies rows: %d", len(out))
    by_pump = out.groupby("pump_id").agg(
        iso=("iso_anomaly", "sum"),
        zscore=("anomaly_zscore", "sum"),
        final=("final_anomaly", "sum"),
    )
    for pump_id, row in by_pump.iterrows():
        logger.info(
            "pump %d: iso=%d zscore=%d final=%d", pump_id, row["iso"], row["zscore"], row["final"]
        )


if __name__ == "__main__":
    main()
