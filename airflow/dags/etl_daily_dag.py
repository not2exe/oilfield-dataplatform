"""ETL daily pipeline: extract Postgres -> MinIO, validate, build marts, validate.

Incremental по умолчанию (etl_state), reference-таблицы — full refresh.
Граф: start -> extract -> data_quality_raw -> process -> data_quality_marts -> end.
"""
from __future__ import annotations

import json
import logging

import pendulum
from airflow.decorators import dag, task
from airflow.exceptions import AirflowException
from airflow.operators.empty import EmptyOperator
from airflow.utils.task_group import TaskGroup

from common.callbacks import on_failure_callback, on_success_callback
from common.config import (
    CRITICAL_NULL_COLUMNS,
    DAG_OWNER,
    DEFAULT_RETRIES,
    DEFAULT_RETRY_DELAY,
    ETL_SCHEDULE,
    EXTRACTION_TABLES_FULL_REFRESH,
    EXTRACTION_TABLES_INCREMENTAL,
    FRESHNESS_HOURS,
    MART_PRIMARY_KEYS,
    NULL_THRESHOLD_PCT,
    PROCESS_MARTS,
    START_DATE,
    SUSPENDED_WELL_ID,
)

logger = logging.getLogger("airflow.task")

default_args = {
    "owner": DAG_OWNER,
    "retries": DEFAULT_RETRIES,
    "retry_delay": DEFAULT_RETRY_DELAY,
    "on_failure_callback": on_failure_callback,
    "on_success_callback": on_success_callback,
}


@dag(
    dag_id="etl_daily",
    schedule=ETL_SCHEDULE,
    start_date=pendulum.instance(START_DATE, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    default_args=default_args,
    tags=["etl", "daily"],
    doc_md=__doc__,
)
def etl_daily():
    start = EmptyOperator(task_id="start")
    end = EmptyOperator(task_id="end")

    @task
    def extract_full(table: str):
        from etl.extract_to_minio import extract_table
        extract_table(table, mode="full")

    @task
    def extract_incremental(table: str, data_interval_start=None):
        from etl.extract_to_minio import extract_table
        extract_table(table, mode="incremental", execution_date=data_interval_start)

    @task
    def dq_null_check():
        import pandas as pd
        from etl.utils import get_pg_engine

        engine = get_pg_engine()
        report, failures = [], []
        for table, cols in CRITICAL_NULL_COLUMNS.items():
            where = f" WHERE well_id <> {SUSPENDED_WELL_ID}" if table == "production" else ""
            df = pd.read_sql(f"SELECT {', '.join(cols)} FROM public.{table}{where}", engine)
            if df.empty:
                report.append({"table": table, "status": "skip", "reason": "no rows"})
                continue
            for col in cols:
                null_pct = round(100 * float(df[col].isna().mean()), 2)
                status = "fail" if null_pct > NULL_THRESHOLD_PCT else "pass"
                report.append({"table": table, "column": col, "null_pct": null_pct,
                               "threshold": NULL_THRESHOLD_PCT, "status": status})
                if status == "fail":
                    failures.append(f"{table}.{col}={null_pct}%")
        logger.info("DQ_NULL_CHECK %s", json.dumps(report, ensure_ascii=False))
        if failures:
            raise AirflowException("null check failed: " + "; ".join(failures))

    @task
    def dq_row_count_check(data_interval_start=None):
        import pandas as pd
        from etl.utils import get_pg_engine

        if data_interval_start is not None and data_interval_start.date() < START_DATE.date():
            logger.info("DQ_ROW_COUNT skipped (catchup date %s < %s)",
                        data_interval_start.date(), START_DATE.date())
            return
        engine = get_pg_engine()
        report, failures = [], []
        for table in EXTRACTION_TABLES_INCREMENTAL:
            rows = int(pd.read_sql(f"SELECT COUNT(*) AS n FROM public.{table}", engine)["n"].iloc[0])
            status = "pass" if rows >= 1 else "fail"
            report.append({"table": table, "rows": rows, "status": status})
            if status == "fail":
                failures.append(table)
        logger.info("DQ_ROW_COUNT %s", json.dumps(report, ensure_ascii=False))
        if failures:
            raise AirflowException("empty incremental tables: " + ", ".join(failures))

    @task
    def dq_freshness_check():
        from datetime import datetime, timezone

        import pandas as pd
        from etl.utils import get_pg_engine

        engine = get_pg_engine()
        last = pd.read_sql("SELECT MAX(updated_at) AS ts FROM etl_state", engine)["ts"].iloc[0]
        if last is None:
            raise AirflowException("etl_state is empty; extraction never ran")
        age_hours = (datetime.now(timezone.utc).replace(tzinfo=None)
                     - pd.Timestamp(last).to_pydatetime()).total_seconds() / 3600
        status = "pass" if age_hours <= FRESHNESS_HOURS else "fail"
        logger.info("DQ_FRESHNESS %s", json.dumps(
            {"last_loaded": str(last), "age_hours": round(age_hours, 2),
             "threshold_hours": FRESHNESS_HOURS, "status": status}, ensure_ascii=False))
        if status == "fail":
            raise AirflowException(f"stale etl_state: {age_hours:.1f}h > {FRESHNESS_HOURS}h")

    @task
    def build_mart(mart: str):
        from process_to_marts import run
        run(mart)

    @task
    def dq_marts_not_empty():
        import pandas as pd
        from etl.utils import get_pg_engine

        engine = get_pg_engine()
        report, failures = [], []
        for mart in MART_PRIMARY_KEYS:
            rows = int(pd.read_sql(f"SELECT COUNT(*) AS n FROM marts.{mart}", engine)["n"].iloc[0])
            status = "pass" if rows > 0 else "fail"
            report.append({"mart": mart, "rows": rows, "status": status})
            if status == "fail":
                failures.append(mart)
        logger.info("DQ_MARTS_NOT_EMPTY %s", json.dumps(report, ensure_ascii=False))
        if failures:
            raise AirflowException("empty marts: " + ", ".join(failures))

    @task
    def dq_marts_pk_integrity():
        import pandas as pd
        from etl.utils import get_pg_engine

        engine = get_pg_engine()
        report, failures = [], []
        for mart, keys in MART_PRIMARY_KEYS.items():
            key_list = ", ".join(keys)
            q = (f"SELECT COUNT(*) - COUNT(DISTINCT ({key_list})) AS dup "
                 f"FROM marts.{mart}")
            dup = int(pd.read_sql(q, engine)["dup"].iloc[0])
            status = "pass" if dup == 0 else "fail"
            report.append({"mart": mart, "pk": keys, "duplicates": dup, "status": status})
            if status == "fail":
                failures.append(f"{mart}({dup})")
        logger.info("DQ_MARTS_PK %s", json.dumps(report, ensure_ascii=False))
        if failures:
            raise AirflowException("pk duplicates: " + ", ".join(failures))

    with TaskGroup("extract") as extract_group:
        [extract_full.override(task_id=f"extract_{t}")(t) for t in EXTRACTION_TABLES_FULL_REFRESH]
        [extract_incremental.override(task_id=f"extract_{t}")(t) for t in EXTRACTION_TABLES_INCREMENTAL]

    with TaskGroup("data_quality_raw") as dq_raw_group:
        dq_null_check.override(task_id="dq_null_check")()
        dq_row_count_check.override(task_id="dq_row_count_check")()
        dq_freshness_check.override(task_id="dq_freshness_check")()

    with TaskGroup("process") as process_group:
        [build_mart.override(task_id=f"build_{m}")(m) for m in PROCESS_MARTS]

    with TaskGroup("data_quality_marts") as dq_marts_group:
        dq_marts_not_empty.override(task_id="dq_marts_not_empty")()
        dq_marts_pk_integrity.override(task_id="dq_marts_pk_integrity")()

    start >> extract_group >> dq_raw_group >> process_group >> dq_marts_group >> end


etl_daily()
