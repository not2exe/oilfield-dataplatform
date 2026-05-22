# ml/train.py
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from ml.dataset import FEATURE_COLUMNS, TARGET_COLUMN, build_training_dataset, get_engine

SPLIT_DATE = "2025-10-23"
RANDOM_STATE = 42
MODELS_DIR = Path(__file__).resolve().parent / "models"
METRICS_PATH = MODELS_DIR / "metrics.json"

try:
    from sklearn.metrics import root_mean_squared_error as _rmse
except ImportError:
    from sklearn.metrics import mean_squared_error

    def _rmse(y_true, y_pred):
        return mean_squared_error(y_true, y_pred, squared=False)


def build_models():
    linear = Pipeline(
        [("scaler", StandardScaler()), ("model", LinearRegression())]
    )
    forest = Pipeline(
        [
            (
                "model",
                RandomForestRegressor(
                    n_estimators=200,
                    max_depth=8,
                    min_samples_leaf=2,
                    random_state=RANDOM_STATE,
                    n_jobs=-1,
                ),
            )
        ]
    )
    return {"linear_regression": linear, "random_forest": forest}


def time_split(df):
    split = pd.Timestamp(SPLIT_DATE)
    train = df[df["date"] <= split].reset_index(drop=True)
    test = df[df["date"] > split].reset_index(drop=True)
    return train, test


def _score(model, X, y):
    pred = model.predict(X)
    return {
        "mae": float(mean_absolute_error(y, pred)),
        "rmse": float(_rmse(y, pred)),
        "r2": float(r2_score(y, pred)),
    }


def run_training(engine=None, save=True):
    engine = engine or get_engine()
    df = build_training_dataset(engine)
    train, test = time_split(df)
    X_train, y_train = train[FEATURE_COLUMNS], train[TARGET_COLUMN]
    X_test, y_test = test[FEATURE_COLUMNS], test[TARGET_COLUMN]

    models = build_models()
    metrics = {}
    for name, model in models.items():
        model.fit(X_train, y_train)
        tr = _score(model, X_train, y_train)
        te = _score(model, X_test, y_test)
        metrics[name] = {
            "mae_train": tr["mae"], "rmse_train": tr["rmse"], "r2_train": tr["r2"],
            "mae_test": te["mae"], "rmse_test": te["rmse"], "r2_test": te["r2"],
        }

    best = min(metrics, key=lambda n: metrics[n]["rmse_test"])
    meta = {
        **metrics,
        "best_model": best,
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "feature_names": FEATURE_COLUMNS,
        "train_size": int(len(train)),
        "test_size": int(len(test)),
    }

    if save:
        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        joblib.dump(models["linear_regression"], MODELS_DIR / "linear_regression.joblib")
        joblib.dump(models["random_forest"], MODELS_DIR / "random_forest.joblib")
        joblib.dump(models[best], MODELS_DIR / "best_model.joblib")
        METRICS_PATH.write_text(json.dumps(meta, indent=2))

    return meta


def main():
    parser = argparse.ArgumentParser(description="Train oil-rate forecasting models")
    parser.add_argument("--no-save", action="store_true", help="evaluate without writing artifacts")
    args = parser.parse_args()

    meta = run_training(save=not args.no_save)
    for name in ("linear_regression", "random_forest"):
        m = meta[name]
        print(
            f"{name:18s} "
            f"train MAE={m['mae_train']:.3f} RMSE={m['rmse_train']:.3f} R2={m['r2_train']:.3f} | "
            f"test MAE={m['mae_test']:.3f} RMSE={m['rmse_test']:.3f} R2={m['r2_test']:.3f}"
        )
    print(f"best model (by test RMSE): {meta['best_model']}")
    if args.no_save:
        print("artifacts not written (--no-save)")
    else:
        print(f"artifacts written to {MODELS_DIR}")


if __name__ == "__main__":
    main()
