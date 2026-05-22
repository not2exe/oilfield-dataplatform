# superset/init/build_forecast_dashboard.py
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
DASHBOARD_SLUG = "forecast"

LONG_SQL = (
    "SELECT date, well_id, 'actual' AS series, y_true AS value, is_test "
    "FROM marts.mart_predictions\n"
    "UNION ALL\n"
    "SELECT date, well_id, 'linear' AS series, y_pred_linear AS value, is_test "
    "FROM marts.mart_predictions\n"
    "UNION ALL\n"
    "SELECT date, well_id, 'rf' AS series, y_pred_rf AS value, is_test "
    "FROM marts.mart_predictions"
)

CHART_TITLES = {
    "fc_line": "Фактический и прогнозный дебит",
    "fc_scatter": "Predicted vs Actual",
    "fc_mae_by_day": "MAE по дням",
    "fc_importance": "Важность признаков (Random Forest)",
    "fc_kpi_mae": "MAE (test)",
    "fc_kpi_rmse": "RMSE (test)",
    "fc_kpi_acc": "Точность, %",
}

FORECAST_DATASETS = {"mart_predictions", "mart_feature_importance", "mart_predictions_long"}


def client():
    s = requests.Session()
    r = s.post(
        f"{BASE}/api/v1/security/login",
        json={"username": ADMIN, "password": ADMIN_PW, "provider": "db", "refresh": True},
    )
    r.raise_for_status()
    s.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    csrf = s.get(f"{BASE}/api/v1/security/csrf_token/").json()["result"]
    s.headers["X-CSRFToken"] = csrf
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
    payload = {
        "database_name": DB_NAME,
        "sqlalchemy_uri": PG_URI,
        "expose_in_sqllab": True,
        "allow_ctas": True,
        "allow_cvas": True,
        "allow_dml": False,
    }
    r = s.post(f"{BASE}/api/v1/database/", json=payload)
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
        if same_db and d.get("table_name") in FORECAST_DATASETS:
            s.delete(f"{BASE}/api/v1/dataset/{d['id']}")


def create_dataset(s, db_id, table_name, sql=None, main_dttm=None, description=""):
    payload = {"database": db_id, "schema": "marts", "table_name": table_name}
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


def sql_metric(expr, label):
    return {"expressionType": "SQL", "sqlExpression": expr, "label": label, "hasCustomLabel": True}


def test_filter():
    return {
        "clause": "WHERE",
        "expressionType": "SQL",
        "sqlExpression": "is_test = true",
        "label": "is_test",
    }


def chart_params(slug, ds):
    if slug == "fc_line":
        return ds["long"], {
            "viz_type": "echarts_timeseries_line",
            "x_axis": "date",
            "time_grain_sqla": "P1D",
            "metrics": [metric("value", "AVG")],
            "groupby": ["series"],
            "x_axis_title": "Дата",
            "y_axis_title": "Дебит, тонн",
            "show_legend": True,
            "legendOrientation": "top",
            "color_scheme": "supersetColors",
            "row_limit": 10000,
        }
    if slug == "fc_scatter":
        return ds["pred"], {
            "viz_type": "echarts_timeseries_scatter",
            "x_axis": "y_true",
            "metrics": [metric("y_pred_best", "AVG")],
            "groupby": ["well_id"],
            "x_axis_title": "Факт, тонн",
            "y_axis_title": "Прогноз, тонн",
            "show_legend": True,
            "color_scheme": "supersetColors",
            "row_limit": 10000,
        }
    if slug == "fc_mae_by_day":
        return ds["pred"], {
            "viz_type": "echarts_timeseries_bar",
            "x_axis": "date",
            "time_grain_sqla": "P1D",
            "metrics": [metric("abs_error_best", "AVG")],
            "groupby": [],
            "adhoc_filters": [test_filter()],
            "x_axis_title": "Дата",
            "y_axis_title": "MAE, тонн",
            "show_legend": False,
            "color_scheme": "supersetColors",
            "row_limit": 10000,
        }
    if slug == "fc_importance":
        return ds["importance"], {
            "viz_type": "echarts_timeseries_bar",
            "x_axis": "feature_name",
            "metrics": [metric("importance", "SUM")],
            "groupby": [],
            "orientation": "horizontal",
            "order_desc": True,
            "row_limit": 100,
            "show_legend": False,
            "x_axis_title": "Признак",
            "y_axis_title": "Важность",
            "color_scheme": "supersetColors",
        }
    if slug == "fc_kpi_mae":
        return ds["pred"], {
            "viz_type": "big_number_total",
            "metric": metric("abs_error_best", "AVG"),
            "adhoc_filters": [test_filter()],
            "subheader": "средняя абсолютная ошибка",
            "y_axis_format": ".2f",
        }
    if slug == "fc_kpi_rmse":
        return ds["pred"], {
            "viz_type": "big_number_total",
            "metric": sql_metric("SQRT(AVG(POWER(abs_error_best, 2)))", "RMSE"),
            "adhoc_filters": [test_filter()],
            "subheader": "корень из средней квадратичной ошибки",
            "y_axis_format": ".2f",
        }
    if slug == "fc_kpi_acc":
        return ds["pred"], {
            "viz_type": "big_number_total",
            "metric": sql_metric("100 - 100 * AVG(rel_error_best)", "Точность"),
            "adhoc_filters": [test_filter()],
            "subheader": "100 − средняя относительная ошибка",
            "y_axis_format": ".1f",
        }
    raise ValueError(slug)


def create_chart(s, slug, ds_ids):
    ds_for_params = {
        "pred": ds_ids["mart_predictions"],
        "long": ds_ids["mart_predictions_long"],
        "importance": ds_ids["mart_feature_importance"],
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
        pos[cid] = {
            "type": "CHART", "id": cid, "children": [],
            "meta": {"width": width, "height": height, "chartId": chart_ids[slug],
                     "sliceName": CHART_TITLES[slug]},
        }
        return cid

    def add_markdown(code, width, height):
        mid = f"MARKDOWN-{uuid.uuid4().hex[:8]}"
        pos[mid] = {"type": "MARKDOWN", "id": mid, "children": [],
                    "meta": {"width": width, "height": height, "code": code}}
        return mid

    rows = [
        [add_markdown(header_md, 12, 6)],
        [add_chart("fc_kpi_mae", 4, 14), add_chart("fc_kpi_rmse", 4, 14),
         add_chart("fc_kpi_acc", 4, 14)],
        [add_chart("fc_line", 12, 50)],
        [add_chart("fc_scatter", 6, 50), add_chart("fc_mae_by_day", 6, 50)],
        [add_chart("fc_importance", 12, 50)],
    ]
    for children in rows:
        row_id = f"ROW-{uuid.uuid4().hex[:8]}"
        pos[row_id] = {"type": "ROW", "id": row_id, "children": children,
                       "meta": {"background": "BACKGROUND_TRANSPARENT"}}
        pos["GRID_ID"]["children"].append(row_id)
        for ch in children:
            pos[ch]["parents"] = ["ROOT_ID", "GRID_ID", row_id]
    return pos


def native_filters(pred_ds_id):
    time_filter = {
        "id": f"NATIVE_FILTER-{uuid.uuid4().hex[:8]}",
        "name": "Период",
        "filterType": "filter_time",
        "type": "NATIVE_FILTER",
        "targets": [{"datasetId": pred_ds_id}],
        "controlValues": {},
        "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
        "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": []},
        "description": "",
    }

    def select(name, column, multi):
        return {
            "id": f"NATIVE_FILTER-{uuid.uuid4().hex[:8]}",
            "name": name,
            "filterType": "filter_select",
            "type": "NATIVE_FILTER",
            "targets": [{"datasetId": pred_ds_id, "column": {"name": column}}],
            "controlValues": {"multiSelect": multi, "enableEmptyFilter": False,
                              "searchAllOptions": False, "inverseSelection": False,
                              "defaultToFirstItem": False},
            "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
            "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": []},
            "description": "",
        }

    return [time_filter, select("Скважина", "well_id", True), select("Тест/обучение", "is_test", False)]


def main():
    s = client()
    cleanup(s)
    db_id = get_or_create_database(s)

    ds_ids = {
        "mart_predictions": create_dataset(
            s, db_id, "mart_predictions", main_dttm="date",
            description="Прогнозы дебита: факт, обе модели, ошибки"),
        "mart_feature_importance": create_dataset(
            s, db_id, "mart_feature_importance",
            description="Важность признаков Random Forest"),
        "mart_predictions_long": create_dataset(
            s, db_id, "mart_predictions_long", sql=LONG_SQL, main_dttm="date",
            description="Прогнозы в длинном формате для линейного графика"),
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
        "# ML-прогноз дебита нефти\n\n"
        "Модель: Random Forest (победитель по test RMSE). "
        "Период тестирования: 24–30.10.2025."
    )
    pos = build_layout(chart_ids, header_md)
    json_meta = {
        "color_scheme": "supersetColors",
        "refresh_frequency": 0,
        "native_filter_configuration": native_filters(ds_ids["mart_predictions"]),
        "cross_filters_enabled": True,
    }
    payload = {
        "dashboard_title": "ML-прогноз дебита (Forecast)",
        "slug": DASHBOARD_SLUG,
        "css": "",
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
