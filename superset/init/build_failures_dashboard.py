# superset/init/build_failures_dashboard.py
import json
import os
import uuid

import requests

BASE = os.getenv("SUPERSET_BASE", "http://localhost:8088")
ADMIN = os.getenv("SUPERSET_ADMIN", "admin")
ADMIN_PW = os.getenv("SUPERSET_ADMIN_PASSWORD", "admin")

PG_URI = (
    f"postgresql+psycopg2://{os.environ['POSTGRES_USER']}:{os.environ['POSTGRES_PASSWORD']}"
    "@postgres:5432/oilfield"
)

DB_NAME = "oil_marts"
DASHBOARD_SLUG = "failures"

FAILURES_SQL = (
    "SELECT pf.failure_id, pf.pump_id, pf.failure_date, pf.failure_type, "
    "pf.downtime_hours, p.well_id, p.manufacturer, p.model\n"
    "FROM public.pump_failures pf\n"
    "JOIN public.pumps p ON p.pump_id = pf.pump_id"
)
PRE_FAILURE_FILTER = "timestamp >= '2025-10-01 00:00:00'"

CHART_TITLES = {
    "fail_anomaly_scatter": "Аномалии по показателю вибрации",
    "fail_pre_failure_line": "Рост вибрации и температуры перед отказом",
    "fail_zscore_heatmap": "Z-score по насосам и времени",
    "fail_risk_by_pump": "Текущий риск отказа по насосам",
    "fail_risk_pie": "Распределение записей по уровням риска",
    "fail_log_table": "Журнал отказов",
    "fail_kpi_total": "Всего отказов",
    "fail_kpi_highrisk": "Насосов в high-risk",
    "fail_kpi_avgvib": "Средняя вибрация в аномалиях",
}

FAILURES_DATASETS = {
    "mart_pump_anomalies", "mart_pump_risk", "mart_pump_risk_latest", "pump_failures_with_pump",
}


def client():
    s = requests.Session()
    r = s.post(
        f"{BASE}/api/v1/security/login",
        json={"username": ADMIN, "password": ADMIN_PW, "provider": "db", "refresh": True},
    )
    r.raise_for_status()
    s.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    s.headers["X-CSRFToken"] = s.get(f"{BASE}/api/v1/security/csrf_token/").json()["result"]
    s.headers["Referer"] = BASE
    return s


def find_all(s, resource):
    out, page = [], 0
    while True:
        r = s.get(f"{BASE}/api/v1/{resource}/?q=(page:{page},page_size:100)")
        if r.status_code != 200:
            break
        result = r.json().get("result", [])
        out.extend(result)
        if len(result) < 100:
            break
        page += 1
    return out


def get_or_create_database(s):
    for db in find_all(s, "database"):
        if db.get("database_name") == DB_NAME:
            return db["id"]
    r = s.post(f"{BASE}/api/v1/database/", json={
        "database_name": DB_NAME, "sqlalchemy_uri": PG_URI, "expose_in_sqllab": True,
        "allow_ctas": True, "allow_cvas": True, "allow_dml": False,
    })
    r.raise_for_status()
    return r.json()["id"]


def cleanup(s):
    for d in find_all(s, "dashboard"):
        if d.get("slug") == DASHBOARD_SLUG:
            s.delete(f"{BASE}/api/v1/dashboard/{d['id']}")
    chart_names = set(CHART_TITLES.values())
    for c in find_all(s, "chart"):
        if c.get("slice_name") in chart_names:
            s.delete(f"{BASE}/api/v1/chart/{c['id']}")
    for d in find_all(s, "dataset"):
        same_db = d.get("database", {}).get("database_name") == DB_NAME
        if same_db and d.get("table_name") in FAILURES_DATASETS:
            s.delete(f"{BASE}/api/v1/dataset/{d['id']}")


def create_dataset(s, db_id, table_name, schema="marts", sql=None, main_dttm=None, description=""):
    payload = {"database": db_id, "schema": schema, "table_name": table_name}
    if sql:
        payload["sql"] = sql
    r = s.post(f"{BASE}/api/v1/dataset/", json=payload)
    r.raise_for_status()
    ds_id = r.json()["id"]
    put = {"description": description}
    if main_dttm:
        put["main_dttm_col"] = main_dttm
    s.put(f"{BASE}/api/v1/dataset/{ds_id}", json=put)
    return ds_id


def metric(col, agg, label=None):
    return {
        "expressionType": "SIMPLE",
        "column": {"column_name": col},
        "aggregate": agg,
        "label": label or f"{agg}({col})",
        "hasCustomLabel": bool(label),
    }


def count_metric():
    return {"expressionType": "SQL", "sqlExpression": "COUNT(*)", "label": "count", "hasCustomLabel": True}


def sql_filter(expr):
    return {"clause": "WHERE", "expressionType": "SQL", "sqlExpression": expr, "label": expr}


def chart_params(slug, ds):
    if slug == "fail_anomaly_scatter":
        return ds["anomalies"], {
            "viz_type": "echarts_timeseries_scatter",
            "x_axis": "timestamp",
            "time_grain_sqla": "PT1H",
            "metrics": [metric("vibration", "AVG")],
            "groupby": ["pump_id", "final_anomaly"],
            "x_axis_title": "Время",
            "y_axis_title": "Вибрация",
            "show_legend": True,
            "color_scheme": "supersetColors",
            "row_limit": 10000,
        }
    if slug == "fail_pre_failure_line":
        return ds["anomalies"], {
            "viz_type": "echarts_timeseries_line",
            "x_axis": "timestamp",
            "time_grain_sqla": "PT1H",
            "metrics": [metric("vibration", "AVG"), metric("temperature", "AVG")],
            "groupby": [],
            "adhoc_filters": [sql_filter(PRE_FAILURE_FILTER)],
            "x_axis_title": "Время",
            "y_axis_title": "Значение",
            "show_legend": True,
            "color_scheme": "supersetColors",
            "row_limit": 10000,
        }
    if slug == "fail_zscore_heatmap":
        return ds["anomalies"], {
            "viz_type": "heatmap",
            "all_columns_x": "timestamp",
            "all_columns_y": "pump_id",
            "metric": metric("z_max", "MAX"),
            "linear_color_scheme": "fire",
            "normalize_across": "heatmap",
            "xscale_interval": 1,
            "yscale_interval": 1,
            "left_margin": "auto",
            "bottom_margin": "auto",
            "y_axis_format": "SMART_NUMBER",
            "row_limit": 10000,
        }
    if slug == "fail_risk_by_pump":
        return ds["latest"], {
            "viz_type": "echarts_timeseries_bar",
            "x_axis": "pump_id",
            "metrics": [metric("risk_score", "MAX")],
            "groupby": ["risk_level"],
            "order_desc": True,
            "row_limit": 100,
            "show_legend": True,
            "x_axis_title": "Насос",
            "y_axis_title": "Risk score",
            "color_scheme": "supersetColors",
        }
    if slug == "fail_risk_pie":
        return ds["risk"], {
            "viz_type": "pie",
            "groupby": ["risk_level"],
            "metric": count_metric(),
            "show_legend": True,
            "color_scheme": "supersetColors",
            "row_limit": 100,
        }
    if slug == "fail_log_table":
        return ds["failures"], {
            "viz_type": "table",
            "query_mode": "raw",
            "all_columns": [
                "failure_date", "pump_id", "well_id", "failure_type",
                "downtime_hours", "manufacturer", "model",
            ],
            "order_by_cols": ['["failure_date", false]'],
            "row_limit": 100,
        }
    if slug == "fail_kpi_total":
        return ds["failures"], {
            "viz_type": "big_number_total",
            "metric": count_metric(),
            "subheader": "за период наблюдения",
            "y_axis_format": "SMART_NUMBER",
        }
    if slug == "fail_kpi_highrisk":
        return ds["latest"], {
            "viz_type": "big_number_total",
            "metric": count_metric(),
            "adhoc_filters": [sql_filter("risk_level = 'high'")],
            "subheader": "по последним показаниям",
            "y_axis_format": "SMART_NUMBER",
        }
    if slug == "fail_kpi_avgvib":
        return ds["anomalies"], {
            "viz_type": "big_number_total",
            "metric": metric("vibration", "AVG"),
            "adhoc_filters": [sql_filter("final_anomaly = true")],
            "subheader": "в точках final_anomaly",
            "y_axis_format": ".2f",
        }
    raise ValueError(slug)


def create_chart(s, slug, ds_ids):
    ds_for_params = {
        "anomalies": ds_ids["mart_pump_anomalies"],
        "risk": ds_ids["mart_pump_risk"],
        "latest": ds_ids["mart_pump_risk_latest"],
        "failures": ds_ids["pump_failures_with_pump"],
    }
    ds_id, params = chart_params(slug, ds_for_params)
    params = dict(params)
    params["datasource"] = f"{ds_id}__table"
    payload = {
        "slice_name": CHART_TITLES[slug],
        "viz_type": params["viz_type"],
        "datasource_id": ds_id,
        "datasource_type": "table",
        "params": json.dumps(params),
    }
    r = s.post(f"{BASE}/api/v1/chart/", json=payload)
    if r.status_code != 201:
        print(f"  CHART FAIL {slug}: {r.status_code} {r.text[:300]}")
        return None
    return r.json()["id"]


def build_layout(chart_ids, header_md):
    pos = {
        "DASHBOARD_VERSION_KEY": "v2",
        "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
        "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": [], "parents": ["ROOT_ID"]},
    }

    def add_chart(slug, width, height):
        cid = f"CHART-{uuid.uuid4().hex[:8]}"
        pos[cid] = {"type": "CHART", "id": cid, "children": [],
                    "meta": {"width": width, "height": height, "chartId": chart_ids[slug],
                             "sliceName": CHART_TITLES[slug]}}
        return cid

    def add_markdown(code, width, height):
        mid = f"MARKDOWN-{uuid.uuid4().hex[:8]}"
        pos[mid] = {"type": "MARKDOWN", "id": mid, "children": [],
                    "meta": {"width": width, "height": height, "code": code}}
        return mid

    rows = [
        [add_markdown(header_md, 12, 6)],
        [add_chart("fail_kpi_total", 4, 14), add_chart("fail_kpi_highrisk", 4, 14),
         add_chart("fail_kpi_avgvib", 4, 14)],
        [add_chart("fail_anomaly_scatter", 12, 50)],
        [add_chart("fail_pre_failure_line", 6, 50), add_chart("fail_zscore_heatmap", 6, 50)],
        [add_chart("fail_risk_by_pump", 6, 50), add_chart("fail_risk_pie", 6, 50)],
        [add_chart("fail_log_table", 12, 40)],
    ]
    for children in rows:
        row_id = f"ROW-{uuid.uuid4().hex[:8]}"
        pos[row_id] = {"type": "ROW", "id": row_id, "children": children,
                       "meta": {"background": "BACKGROUND_TRANSPARENT"}}
        pos["GRID_ID"]["children"].append(row_id)
        for ch in children:
            pos[ch]["parents"] = ["ROOT_ID", "GRID_ID", row_id]
    return pos


def native_filters(anomalies_ds_id, risk_ds_id):
    time_filter = {
        "id": f"NATIVE_FILTER-{uuid.uuid4().hex[:8]}",
        "name": "Период", "filterType": "filter_time", "type": "NATIVE_FILTER",
        "targets": [{"datasetId": anomalies_ds_id}], "controlValues": {},
        "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
        "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": []}, "description": "",
    }

    def select(name, ds_id, column, multi):
        return {
            "id": f"NATIVE_FILTER-{uuid.uuid4().hex[:8]}",
            "name": name, "filterType": "filter_select", "type": "NATIVE_FILTER",
            "targets": [{"datasetId": ds_id, "column": {"name": column}}],
            "controlValues": {"multiSelect": multi, "enableEmptyFilter": False,
                              "searchAllOptions": False, "inverseSelection": False,
                              "defaultToFirstItem": False},
            "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
            "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": []}, "description": "",
        }

    return [
        time_filter,
        select("Насос", anomalies_ds_id, "pump_id", True),
        select("Уровень риска", risk_ds_id, "risk_level", True),
    ]


def main():
    s = client()
    cleanup(s)
    db_id = get_or_create_database(s)

    ds_ids = {
        "mart_pump_anomalies": create_dataset(
            s, db_id, "mart_pump_anomalies", main_dttm="timestamp",
            description="Аномалии насосов: z-score + isolation forest"),
        "mart_pump_risk": create_dataset(
            s, db_id, "mart_pump_risk", main_dttm="timestamp",
            description="Risk score отказа по часам"),
        "mart_pump_risk_latest": create_dataset(
            s, db_id, "mart_pump_risk_latest", main_dttm="timestamp",
            description="Текущий risk score по насосам"),
        "pump_failures_with_pump": create_dataset(
            s, db_id, "pump_failures_with_pump", schema="public", sql=FAILURES_SQL,
            main_dttm="failure_date", description="Журнал отказов с контекстом насоса"),
    }
    print("datasets:", ds_ids)

    chart_ids = {}
    for slug in CHART_TITLES:
        cid = create_chart(s, slug, ds_ids)
        if cid:
            chart_ids[slug] = cid
            print(f"  chart ok: {slug} -> {cid}")
    print("charts created:", len(chart_ids), "/", len(CHART_TITLES))

    header_md = (
        "# Аномалии и риск отказа насосов\n\n"
        "Окно: 25.09–04.10.2025. Источник: marts.mart_pump_anomalies, marts.mart_pump_risk."
    )
    pos = build_layout(chart_ids, header_md)
    json_meta = {
        "color_scheme": "supersetColors", "refresh_frequency": 0,
        "native_filter_configuration": native_filters(
            ds_ids["mart_pump_anomalies"], ds_ids["mart_pump_risk"]),
        "cross_filters_enabled": True,
    }
    payload = {
        "dashboard_title": "Аномалии и отказы насосов (Failures)",
        "slug": DASHBOARD_SLUG, "css": "",
        "json_metadata": json.dumps(json_meta),
        "position_json": json.dumps(pos),
        "published": True,
    }
    r = s.post(f"{BASE}/api/v1/dashboard/", json=payload)
    if r.status_code != 201:
        print("DASHBOARD FAIL:", r.status_code, r.text[:500])
        return
    dash_id = r.json()["id"]
    for cid in chart_ids.values():
        s.put(f"{BASE}/api/v1/chart/{cid}", json={"dashboards": [dash_id]})
    print("dashboard ok: id", dash_id, "slug", DASHBOARD_SLUG)


if __name__ == "__main__":
    main()
