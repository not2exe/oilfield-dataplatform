# ml/failure_classifier.py
import argparse
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import joblib
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from ml.dataset import get_engine
from ml.failure_classifier_features import FEATURE_COLUMNS, TARGET_COLUMN, build_failure_dataset

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("ml.failure")

SPLIT_TS = "2025-10-03 12:00:00"
RANDOM_STATE = 42
MODELS_DIR = Path(__file__).resolve().parent / "models" / "failure_classifier"
METRICS_PATH = MODELS_DIR / "metrics.json"


def build_models():
    logreg = Pipeline(
        [
            ("scaler", StandardScaler()),
            ("model", LogisticRegression(
                class_weight="balanced", max_iter=1000, random_state=RANDOM_STATE)),
        ]
    )
    forest = RandomForestClassifier(
        n_estimators=300,
        max_depth=6,
        min_samples_leaf=3,
        class_weight="balanced",
        random_state=RANDOM_STATE,
        n_jobs=-1,
    )
    return {"logistic_regression": logreg, "random_forest": forest}


def time_split(df):
    split = pd.Timestamp(SPLIT_TS)
    train = df[df["timestamp"] <= split].reset_index(drop=True)
    test = df[df["timestamp"] > split].reset_index(drop=True)
    return train, test


def _score(model, X, y):
    pred = model.predict(X)
    proba = model.predict_proba(X)[:, 1]
    both_classes = y.nunique() > 1
    return {
        "precision": float(precision_score(y, pred, zero_division=0)),
        "recall": float(recall_score(y, pred, zero_division=0)),
        "f1": float(f1_score(y, pred, zero_division=0)),
        "roc_auc": float(roc_auc_score(y, proba)) if both_classes else None,
        "pr_auc": float(average_precision_score(y, proba)) if both_classes else None,
        "confusion_matrix": confusion_matrix(y, pred, labels=[0, 1]).tolist(),
    }


def run_training(engine=None, save=True):
    engine = engine or get_engine()
    df = build_failure_dataset(engine)
    logger.info("dataset shape: %s", df.shape)
    logger.info("will_fail_24h distribution:\n%s", df[TARGET_COLUMN].value_counts().to_string())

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
            "precision_train": tr["precision"], "recall_train": tr["recall"], "f1_train": tr["f1"],
            "roc_auc_train": tr["roc_auc"], "pr_auc_train": tr["pr_auc"],
            "confusion_matrix_train": tr["confusion_matrix"],
            "precision_test": te["precision"], "recall_test": te["recall"], "f1_test": te["f1"],
            "roc_auc_test": te["roc_auc"], "pr_auc_test": te["pr_auc"],
            "confusion_matrix_test": te["confusion_matrix"],
        }
        if te["pr_auc"] == 1.0:
            logger.warning(
                "%s PR-AUC test == 1.0; check for target leakage (hours_to_failure must not be a feature)",
                name,
            )

    best = max(metrics, key=lambda n: (metrics[n]["pr_auc_test"] or 0.0))
    meta = {
        **metrics,
        "best_model": best,
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "feature_names": FEATURE_COLUMNS,
        "split_ts": SPLIT_TS,
        "train_size": int(len(train)), "test_size": int(len(test)),
        "train_positive": int(y_train.sum()), "test_positive": int(y_test.sum()),
    }

    if save:
        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        joblib.dump(models["logistic_regression"], MODELS_DIR / "logreg.joblib")
        joblib.dump(models["random_forest"], MODELS_DIR / "random_forest.joblib")
        joblib.dump(models[best], MODELS_DIR / "best_model.joblib")
        METRICS_PATH.write_text(json.dumps(meta, indent=2))

    return meta


def main():
    parser = argparse.ArgumentParser(description="Train pump-failure classifiers (24h horizon)")
    parser.add_argument("--no-save", action="store_true", help="evaluate without writing artifacts")
    args = parser.parse_args()

    meta = run_training(save=not args.no_save)
    print(f"train/test size: {meta['train_size']}/{meta['test_size']} "
          f"(positives {meta['train_positive']}/{meta['test_positive']})")
    for name in ("logistic_regression", "random_forest"):
        m = meta[name]
        print(
            f"{name:20s} "
            f"test P={m['precision_test']:.3f} R={m['recall_test']:.3f} F1={m['f1_test']:.3f} "
            f"ROC-AUC={m['roc_auc_test']} PR-AUC={m['pr_auc_test']}"
        )
    print(f"best model (by test PR-AUC): {meta['best_model']}")


if __name__ == "__main__":
    main()
