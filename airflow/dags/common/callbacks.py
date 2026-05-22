# airflow/dags/common/callbacks.py
import json
import logging

logger = logging.getLogger("airflow.task")


def _base_payload(context):
    ti = context.get("task_instance")
    when = context.get("logical_date") or context.get("execution_date")
    return {
        "dag_id": getattr(ti, "dag_id", None),
        "task_id": getattr(ti, "task_id", None),
        "execution_date": str(when),
        "try_number": getattr(ti, "try_number", None),
    }


def on_failure_callback(context):
    payload = _base_payload(context)
    payload["event"] = "task_failed"
    payload["exception"] = str(context.get("exception"))
    logger.error("TASK_FAILURE %s", json.dumps(payload, ensure_ascii=False, default=str))


def on_success_callback(context):
    payload = _base_payload(context)
    payload["event"] = "task_success"
    payload["duration_seconds"] = getattr(context.get("task_instance"), "duration", None)
    logger.info("TASK_SUCCESS %s", json.dumps(payload, ensure_ascii=False, default=str))
