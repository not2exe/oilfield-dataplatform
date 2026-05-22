# ml/predict.py
import json

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import Boolean, Date, text

from ml.dataset import FEATURE_COLUMNS, TARGET_COLUMN, build_training_dataset, get_engine
from ml.train import MODELS_DIR, METRICS_PATH, SPLIT_DATE

MART_SCHEMA = "marts"


def _write_mart(engine, df, name, dtype, primary_key):
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MART_SCHEMA}"))
        df.to_sql(
            name,
            conn,
            schema=MART_SCHEMA,
            if_exists="replace",
            index=False,
            method="multi",
            dtype=dtype,
        )
        conn.execute(text(f"ALTER TABLE {MART_SCHEMA}.{name} ADD PRIMARY KEY ({primary_key})"))


def run_predictions(engine=None):
    engine = engine or get_engine()
    df = build_training_dataset(engine)

    linear = joblib.load(MODELS_DIR / "linear_regression.joblib")
    forest = joblib.load(MODELS_DIR / "random_forest.joblib")
    meta = json.loads(METRICS_PATH.read_text())
    best_name = meta["best_model"]

    X = df[FEATURE_COLUMNS]
    pred_linear = linear.predict(X)
    pred_rf = forest.predict(X)
    pred_best = pred_rf if best_name == "random_forest" else pred_linear

    y_true = df[TARGET_COLUMN].to_numpy()
    abs_error = np.abs(y_true - pred_best)
    rel_error = np.where(y_true > 0, abs_error / y_true, 0.0)

    predictions = pd.DataFrame(
        {
            "date": df["date"],
            "well_id": df["well_id"].astype(int),
            "y_true": y_true,
            "y_pred_linear": pred_linear,
            "y_pred_rf": pred_rf,
            "y_pred_best": pred_best,
            "abs_error_best": abs_error,
            "rel_error_best": rel_error,
            "is_test": df["date"] > pd.Timestamp(SPLIT_DATE),
        }
    )
    _write_mart(
        engine,
        predictions,
        "mart_predictions",
        dtype={"date": Date(), "is_test": Boolean()},
        primary_key="well_id, date",
    )

    rf_model = forest.named_steps["model"]
    importance = (
        pd.DataFrame(
            {"feature_name": FEATURE_COLUMNS, "importance": rf_model.feature_importances_}
        )
        .sort_values("importance", ascending=False)
        .reset_index(drop=True)
    )
    importance["rank"] = importance.index + 1
    _write_mart(
        engine,
        importance,
        "mart_feature_importance",
        dtype={},
        primary_key="feature_name",
    )

    return predictions, importance


def main():
    predictions, importance = run_predictions()
    test = predictions[predictions["is_test"]]
    print(f"mart_predictions: {len(predictions)} rows ({len(test)} test)")
    print(f"test MAE (best model): {test['abs_error_best'].mean():.3f}")
    print("top features:")
    for _, row in importance.head(3).iterrows():
        print(f"  {row['rank']}. {row['feature_name']}: {row['importance']:.4f}")


if __name__ == "__main__":
    main()
