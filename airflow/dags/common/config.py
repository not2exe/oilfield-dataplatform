# airflow/dags/common/config.py
from datetime import datetime, timedelta

DAG_OWNER = "data-platform"
DEFAULT_RETRIES = 2
DEFAULT_RETRY_DELAY = timedelta(minutes=5)
START_DATE = datetime(2025, 10, 1)

ETL_SCHEDULE = "0 2 * * *"
ML_SCHEDULE = "0 4 * * 0"

EXTRACTION_TABLES_FULL_REFRESH = ["wells", "drivers", "vehicles", "pumps", "oil_stations"]
EXTRACTION_TABLES_INCREMENTAL = [
    "production", "well_targets", "deliveries",
    "well_telemetry", "pump_sensors", "pump_failures",
]

SUSPENDED_WELL_ID = 4
NULL_THRESHOLD_PCT = 20.0
FRESHNESS_HOURS = 24

CRITICAL_NULL_COLUMNS = {
    "production": ["oil_ton", "pressure", "temperature"],
    "well_telemetry": ["pressure_in", "pressure_out", "temperature", "vibration"],
    "deliveries": ["cost_usd", "distance_km", "delay_hours"],
}

PROCESS_MARTS = [
    "mart_production",
    "mart_wells_kpi",
    "mart_telemetry_daily",
    "mart_pump_health",
    "mart_logistics",
]

MART_PRIMARY_KEYS = {
    "mart_production": ["well_id", "date"],
    "mart_wells_kpi": ["well_id"],
    "mart_telemetry_daily": ["well_id", "date"],
    "mart_pump_health": ["pump_id", "timestamp"],
    "mart_logistics": ["delivery_id"],
}

ML_METRIC_THRESHOLDS = {
    "oil_forecast_rmse_test_max": 12.0,
    "failure_pr_auc_test_min": 0.5,
}
