#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

[ -f .env ] || cp .env.example .env
set -a; . ./.env; set +a

COMPOSE="docker compose"
JX="$COMPOSE exec -T -w /home/jovyan/work jupyter"
PSQL="$COMPOSE exec -T postgres psql -U ${POSTGRES_USER} -d ${POSTGRES_DB} -tAc"

PASS=(); FAIL=()
step() {
    local label="$1"; shift
    if "$@"; then
        echo "PASS: $label"; PASS+=("$label")
    else
        echo "FAIL: $label"; FAIL+=("$label")
    fi
}

wait_for_postgres() {
    for _ in $(seq 1 60); do
        if $PSQL "SELECT count(*) FROM wells" 2>/dev/null | grep -qx 5; then
            return 0
        fi
        sleep 5
    done
    return 1
}

check_mart() {
    local mart="$1"
    local n
    n="$($PSQL "SELECT count(*) FROM marts.${mart}" 2>/dev/null || echo 0)"
    [ "${n:-0}" -gt 0 ]
}

check_minio() {
    $JX python - <<'PY'
import os
import s3fs

fs = s3fs.S3FileSystem(
    key=os.environ["MINIO_ACCESS_KEY"],
    secret=os.environ["MINIO_SECRET_KEY"],
    client_kwargs={"endpoint_url": os.environ["MINIO_ENDPOINT"]},
)
bucket = os.environ["MINIO_BUCKET"]
for prefix in ("raw", "processed"):
    assert fs.exists(f"{bucket}/{prefix}"), f"missing {prefix}/ in MinIO"
print("minio raw/ and processed/ present")
PY
}

echo "== 1. recreate stack from scratch =="
$COMPOSE down -v --remove-orphans
$COMPOSE up -d --build
echo "waiting for postgres + seed..."
step "postgres up and seeded" wait_for_postgres

echo "== 2. ETL: extract -> MinIO =="
step "extract_to_minio --table all" $JX python etl/extract_to_minio.py --table all

echo "== 3. processing: raw -> marts =="
step "process_to_marts --mart all" $JX python etl/process_to_marts.py --mart all

echo "== 4. ML pipeline =="
step "ml.train" $JX python -m ml.train
step "ml.predict" $JX python -m ml.predict
step "ml.anomaly_detection" $JX python -m ml.anomaly_detection
step "ml.failure_classifier" $JX python -m ml.failure_classifier
step "ml.risk_score" $JX python -m ml.risk_score
step "ml.logistics_analysis" $JX python -m ml.logistics_analysis

echo "== 5. verify marts =="
for mart in mart_production mart_wells_kpi mart_telemetry_daily mart_pump_health mart_logistics \
            mart_predictions mart_feature_importance mart_pump_anomalies mart_pump_risk \
            mart_pump_risk_latest mart_driver_kpi mart_route_kpi mart_weather_impact \
            mart_delay_factors mart_route_recommendations; do
    step "mart not empty: ${mart}" check_mart "$mart"
done

echo "== 6. verify MinIO layers =="
step "minio raw/ and processed/" check_minio

echo
echo "== summary =="
echo "passed: ${#PASS[@]}"
echo "failed: ${#FAIL[@]}"
if [ "${#FAIL[@]}" -ne 0 ]; then
    printf '  - %s\n' "${FAIL[@]}"
    echo "SMOKE TEST FAILED"
    exit 1
fi
echo "SMOKE TEST PASSED"
