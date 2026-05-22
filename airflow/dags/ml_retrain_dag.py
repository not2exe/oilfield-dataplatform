"""ML weekly retrain: ждёт etl_daily, переобучает модели, скорит, валидирует метрики.

Граф: start -> wait_for_etl -> train -> score -> validate_models -> end.
validate_models не валит DAG при просадке метрик — только пишет warning в лог.
"""
from __future__ import annotations

import json
import logging

import pendulum
from airflow.decorators import dag, task
from airflow.operators.empty import EmptyOperator
from airflow.sensors.external_task import ExternalTaskSensor
from airflow.utils.task_group import TaskGroup

from common.callbacks import on_failure_callback, on_success_callback
from common.config import (
    DAG_OWNER,
    DEFAULT_RETRIES,
    DEFAULT_RETRY_DELAY,
    ML_METRIC_THRESHOLDS,
    ML_SCHEDULE,
    START_DATE,
)

logger = logging.getLogger("airflow.task")

default_args = {
    "owner": DAG_OWNER,
    "retries": DEFAULT_RETRIES,
    "retry_delay": DEFAULT_RETRY_DELAY,
    "on_failure_callback": on_failure_callback,
    "on_success_callback": on_success_callback,
}


def _matching_etl_logical_date(logical_date):
    return logical_date.set(hour=2, minute=0, second=0, microsecond=0)


@dag(
    dag_id="ml_retrain",
    schedule=ML_SCHEDULE,
    start_date=pendulum.instance(START_DATE, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    default_args=default_args,
    tags=["ml", "weekly"],
    doc_md=__doc__,
)
def ml_retrain():
    start = EmptyOperator(task_id="start")
    end = EmptyOperator(task_id="end")

    wait_for_etl = ExternalTaskSensor(
        task_id="wait_for_etl",
        external_dag_id="etl_daily",
        external_task_id="end",
        allowed_states=["success"],
        failed_states=["failed"],
        execution_date_fn=_matching_etl_logical_date,
        mode="reschedule",
        poke_interval=300,
        timeout=3600,
    )

    @task
    def train_oil_forecast():
        from ml.train import run_training
        run_training(save=True)

    @task
    def train_anomaly_detector():
        from ml.anomaly_detection import run_anomaly_detection
        run_anomaly_detection(save=True)

    @task
    def train_failure_classifier():
        from ml.failure_classifier import run_training
        run_training(save=True)

    @task
    def predict_oil_forecast():
        from ml.predict import run_predictions
        run_predictions()

    @task
    def compute_risk_score():
        from ml.risk_score import run_risk_scoring
        run_risk_scoring()

    @task
    def logistics_analysis():
        from ml.logistics_analysis import run_analysis
        run_analysis(save=True)

    @task
    def validate_models():
        from pathlib import Path

        base = Path("/opt/airflow/project/ml/models")
        report, warnings = [], []

        oil = json.loads((base / "metrics.json").read_text())
        rmse = oil["random_forest"]["rmse_test"]
        rmse_max = ML_METRIC_THRESHOLDS["oil_forecast_rmse_test_max"]
        report.append({"model": "oil_forecast_rf", "metric": "rmse_test",
                       "value": rmse, "threshold_max": rmse_max})
        if rmse > rmse_max:
            warnings.append(f"oil RF rmse_test {rmse:.2f} > {rmse_max}")

        fc = json.loads((base / "failure_classifier" / "metrics.json").read_text())
        best = fc["best_model"]
        pr_auc = fc[best]["pr_auc_test"]
        pr_min = ML_METRIC_THRESHOLDS["failure_pr_auc_test_min"]
        report.append({"model": f"failure_{best}", "metric": "pr_auc_test",
                       "value": pr_auc, "threshold_min": pr_min})
        if pr_auc is not None and pr_auc < pr_min:
            warnings.append(f"failure {best} pr_auc_test {pr_auc:.2f} < {pr_min}")

        logger.info("VALIDATE_MODELS %s", json.dumps(report, ensure_ascii=False))
        for w in warnings:
            logger.warning("MODEL_BELOW_THRESHOLD %s", w)

    with TaskGroup("train") as train_group:
        train_oil_forecast.override(task_id="train_oil_forecast")()
        train_anomaly_detector.override(task_id="train_anomaly_detector")()
        train_failure_classifier.override(task_id="train_failure_classifier")()

    with TaskGroup("score") as score_group:
        predict_oil_forecast.override(task_id="predict_oil_forecast")()
        compute_risk_score.override(task_id="compute_risk_score")()
        logistics_analysis.override(task_id="logistics_analysis")()

    validate = validate_models.override(task_id="validate_models")()

    start >> wait_for_etl >> train_group >> score_group >> validate >> end


ml_retrain()
