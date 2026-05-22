# ml/risk_score.py
import logging

import joblib
import pandas as pd
from sqlalchemy import TIMESTAMP, text

from ml.dataset import get_engine
from ml.failure_classifier import MODELS_DIR as CLASSIFIER_DIR
from ml.failure_classifier_features import FEATURE_COLUMNS, build_failure_dataset

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("ml.risk")

LOW_THRESHOLD = 0.33
HIGH_THRESHOLD = 0.66
MART_SCHEMA = "marts"


def _write_mart(engine, df, name, dtype, primary_key):
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MART_SCHEMA}"))
        df.to_sql(name, conn, schema=MART_SCHEMA, if_exists="replace", index=False,
                  method="multi", dtype=dtype)
        conn.execute(text(f"ALTER TABLE {MART_SCHEMA}.{name} ADD PRIMARY KEY ({primary_key})"))


def assign_levels(scores):
    return pd.cut(
        scores,
        bins=[-float("inf"), LOW_THRESHOLD, HIGH_THRESHOLD, float("inf")],
        labels=["low", "medium", "high"],
        right=False,
    ).astype(str)


def run_risk_scoring(engine=None):
    engine = engine or get_engine()
    df = build_failure_dataset(engine)
    model = joblib.load(CLASSIFIER_DIR / "best_model.joblib")

    df["risk_score"] = model.predict_proba(df[FEATURE_COLUMNS])[:, 1]
    df["risk_level"] = assign_levels(df["risk_score"])

    risk = df[["pump_id", "timestamp", "well_id", "risk_score", "risk_level"]].copy()
    risk["pump_id"] = risk["pump_id"].astype(int)
    risk["well_id"] = risk["well_id"].astype(int)
    _write_mart(
        engine, risk, "mart_pump_risk",
        dtype={"timestamp": TIMESTAMP()}, primary_key="pump_id, timestamp",
    )

    latest = (
        risk.sort_values("timestamp")
        .groupby("pump_id", as_index=False)
        .tail(1)
        .reset_index(drop=True)
    )
    _write_mart(
        engine, latest, "mart_pump_risk_latest",
        dtype={"timestamp": TIMESTAMP()}, primary_key="pump_id",
    )

    return risk, latest


def main():
    risk, latest = run_risk_scoring()
    logger.info("mart_pump_risk rows: %d", len(risk))
    logger.info("risk_level distribution:\n%s", risk["risk_level"].value_counts().to_string())
    logger.info("latest risk per pump:\n%s",
                latest[["pump_id", "risk_score", "risk_level"]].to_string(index=False))


if __name__ == "__main__":
    main()
