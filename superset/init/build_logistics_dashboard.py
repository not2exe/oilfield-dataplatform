# superset/init/build_logistics_dashboard.py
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
DASHBOARD_SLUG = "logistics"

CHART_TITLES = {
    "log_delay_weather": "Задержки по погодным условиям",
    "log_cost_distance": "Стоимость vs Расстояние",
    "log_driver_table": "KPI по водителям",
    "log_cost_per_km": "Средний cost/km по водителям",
    "log_top_routes": "Маршруты с максимальной средней задержкой",
    "log_factors": "Влияние факторов на задержку",
    "log_recommendations": "Рекомендации по оптимизации",
    "log_kpi_deliveries": "Всего поставок",
    "log_kpi_delay": "Средняя задержка, ч",
    "log_kpi_ontime": "On-time, %",
    "log_kpi_cpk": "Средний cost/km",
}

LOGISTICS_DATASETS = {
    "mart_logistics", "mart_driver_kpi", "mart_route_kpi",
    "mart_weather_impact", "mart_delay_factors", "mart_route_recommendations",
}


def client():
    s = requests.Session()
    r = s.post(f"{BASE}/api/v1/security/login",
               json={"username": ADMIN, "password": ADMIN_PW, "provider": "db", "refresh": True})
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
        if same_db and d.get("table_name") in LOGISTICS_DATASETS:
            s.delete(f"{BASE}/api/v1/dataset/{d['id']}")


def create_dataset(s, db_id, table_name, main_dttm=None, description=""):
    r = s.post(f"{BASE}/api/v1/dataset/",
               json={"database": db_id, "schema": "marts", "table_name": table_name})
    r.raise_for_status()
    ds_id = r.json()["id"]
    put = {"description": description}
    if main_dttm:
        put["main_dttm_col"] = main_dttm
    s.put(f"{BASE}/api/v1/dataset/{ds_id}", json=put)
    return ds_id


def metric(col, agg, label=None):
    return {"expressionType": "SIMPLE", "column": {"column_name": col}, "aggregate": agg,
            "label": label or f"{agg}({col})", "hasCustomLabel": bool(label)}


def sql_metric(expr, label):
    return {"expressionType": "SQL", "sqlExpression": expr, "label": label, "hasCustomLabel": True}


def route_column():
    return {"label": "route", "sqlExpression": "source || ' -> ' || destination",
            "expressionType": "SQL"}


def chart_params(slug, ds):
    if slug == "log_delay_weather":
        return ds["logistics"], {
            "viz_type": "box_plot",
            "groupby": ["weather_category"],
            "metrics": [metric("delay_hours", "AVG")],
            "whiskerOptions": "Tukey",
            "x_ticks_layout": "auto",
            "color_scheme": "supersetColors",
        }
    if slug == "log_cost_distance":
        return ds["logistics"], {
            "viz_type": "bubble_v2",
            "entity": "delivery_id",
            "dimension": "weather_category",
            "x": metric("distance_km", "AVG"),
            "y": metric("cost_usd", "AVG"),
            "size": metric("volume_ton", "AVG", "volume"),
            "row_limit": 1000,
            "x_axis_title": "Расстояние, км",
            "y_axis_title": "Стоимость, USD",
            "color_scheme": "supersetColors",
        }
    if slug == "log_driver_table":
        return ds["driver"], {
            "viz_type": "table",
            "query_mode": "raw",
            "all_columns": [
                "rank_by_on_time", "driver_name", "region", "experience_years",
                "deliveries_count", "on_time_pct", "avg_delay_hours", "avg_cost_per_km",
            ],
            "order_by_cols": ['["rank_by_on_time", true]'],
            "row_limit": 100,
            "conditional_formatting": [
                {"column": "on_time_pct", "operator": ">=", "targetValue": 90, "colorScheme": "#1a9850"},
                {"column": "on_time_pct", "operator": "<", "targetValue": 70, "colorScheme": "#e04355"},
            ],
        }
    if slug == "log_cost_per_km":
        return ds["driver"], {
            "viz_type": "echarts_timeseries_bar",
            "x_axis": "driver_name",
            "metrics": [metric("avg_cost_per_km", "AVG")],
            "groupby": [],
            "order_desc": False,
            "row_limit": 100,
            "show_legend": False,
            "x_axis_title": "Водитель",
            "y_axis_title": "Cost per km, USD",
            "color_scheme": "supersetColors",
        }
    if slug == "log_top_routes":
        return ds["route"], {
            "viz_type": "echarts_timeseries_bar",
            "x_axis": route_column(),
            "metrics": [metric("avg_delay_hours", "MAX")],
            "groupby": [],
            "orientation": "horizontal",
            "order_desc": True,
            "row_limit": 10,
            "show_legend": False,
            "x_axis_title": "Маршрут",
            "y_axis_title": "Средняя задержка, ч",
            "color_scheme": "supersetColors",
        }
    if slug == "log_factors":
        return ds["factors"], {
            "viz_type": "echarts_timeseries_bar",
            "x_axis": "factor",
            "metrics": [metric("abs_coefficient", "SUM")],
            "groupby": [],
            "orientation": "horizontal",
            "order_desc": True,
            "row_limit": 10,
            "show_legend": False,
            "x_axis_title": "Фактор",
            "y_axis_title": "|коэффициент|",
            "color_scheme": "supersetColors",
        }
    if slug == "log_recommendations":
        return ds["recommendations"], {
            "viz_type": "table",
            "query_mode": "raw",
            "all_columns": [
                "source", "destination", "deliveries_count", "avg_delay_hours",
                "avg_cost_per_km", "recommendation",
            ],
            "order_by_cols": ['["avg_delay_hours", false]'],
            "row_limit": 100,
        }
    if slug == "log_kpi_deliveries":
        return ds["logistics"], {
            "viz_type": "big_number_total",
            "metric": sql_metric("COUNT(*)", "deliveries"),
            "subheader": "октябрь 2025",
            "y_axis_format": "SMART_NUMBER",
        }
    if slug == "log_kpi_delay":
        return ds["logistics"], {
            "viz_type": "big_number_total",
            "metric": metric("delay_hours", "AVG"),
            "subheader": "на поставку",
            "y_axis_format": ".2f",
        }
    if slug == "log_kpi_ontime":
        return ds["logistics"], {
            "viz_type": "big_number_total",
            "metric": sql_metric("100 - 100.0 * AVG(CASE WHEN is_delayed THEN 1 ELSE 0 END)", "ontime"),
            "subheader": "доля без задержки",
            "y_axis_format": ".1f",
        }
    if slug == "log_kpi_cpk":
        return ds["logistics"], {
            "viz_type": "big_number_total",
            "metric": metric("cost_per_km", "AVG"),
            "subheader": "USD за км",
            "y_axis_format": ".2f",
        }
    raise ValueError(slug)


def create_chart(s, slug, ds_ids):
    ds_for_params = {
        "logistics": ds_ids["mart_logistics"],
        "driver": ds_ids["mart_driver_kpi"],
        "route": ds_ids["mart_route_kpi"],
        "factors": ds_ids["mart_delay_factors"],
        "recommendations": ds_ids["mart_route_recommendations"],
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
        [add_chart("log_kpi_deliveries", 3, 14), add_chart("log_kpi_delay", 3, 14),
         add_chart("log_kpi_ontime", 3, 14), add_chart("log_kpi_cpk", 3, 14)],
        [add_chart("log_delay_weather", 6, 50), add_chart("log_cost_distance", 6, 50)],
        [add_chart("log_driver_table", 7, 50), add_chart("log_cost_per_km", 5, 50)],
        [add_chart("log_top_routes", 6, 50), add_chart("log_factors", 6, 50)],
        [add_chart("log_recommendations", 12, 45)],
    ]
    for children in rows:
        row_id = f"ROW-{uuid.uuid4().hex[:8]}"
        pos[row_id] = {"type": "ROW", "id": row_id, "children": children,
                       "meta": {"background": "BACKGROUND_TRANSPARENT"}}
        pos["GRID_ID"]["children"].append(row_id)
        for ch in children:
            pos[ch]["parents"] = ["ROOT_ID", "GRID_ID", row_id]
    return pos


def native_filters(logistics_ds_id):
    time_filter = {
        "id": f"NATIVE_FILTER-{uuid.uuid4().hex[:8]}",
        "name": "Период", "filterType": "filter_time", "type": "NATIVE_FILTER",
        "targets": [{"datasetId": logistics_ds_id}], "controlValues": {},
        "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
        "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": []}, "description": "",
    }

    def select(name, column):
        return {
            "id": f"NATIVE_FILTER-{uuid.uuid4().hex[:8]}",
            "name": name, "filterType": "filter_select", "type": "NATIVE_FILTER",
            "targets": [{"datasetId": logistics_ds_id, "column": {"name": column}}],
            "controlValues": {"multiSelect": True, "enableEmptyFilter": False,
                              "searchAllOptions": False, "inverseSelection": False,
                              "defaultToFirstItem": False},
            "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
            "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": []}, "description": "",
        }

    return [time_filter, select("Погода", "weather_category"),
            select("Водитель", "driver_name"), select("Продукт", "product_type")]


def main():
    s = client()
    cleanup(s)
    db_id = get_or_create_database(s)

    ds_ids = {
        "mart_logistics": create_dataset(s, db_id, "mart_logistics", main_dttm="date",
                                         description="Поставки с фичами стоимости и задержек"),
        "mart_driver_kpi": create_dataset(s, db_id, "mart_driver_kpi",
                                          description="KPI водителей"),
        "mart_route_kpi": create_dataset(s, db_id, "mart_route_kpi",
                                         description="KPI маршрутов"),
        "mart_weather_impact": create_dataset(s, db_id, "mart_weather_impact",
                                              description="Влияние погоды на задержки"),
        "mart_delay_factors": create_dataset(s, db_id, "mart_delay_factors",
                                             description="Коэффициенты регрессии задержки"),
        "mart_route_recommendations": create_dataset(s, db_id, "mart_route_recommendations",
                                                     description="Рекомендации по маршрутам"),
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
        "# Логистика и поставки\n\n"
        "Период: октябрь 2025. Источник: marts.mart_logistics и связанные витрины."
    )
    pos = build_layout(chart_ids, header_md)
    json_meta = {
        "color_scheme": "supersetColors", "refresh_frequency": 0,
        "native_filter_configuration": native_filters(ds_ids["mart_logistics"]),
        "cross_filters_enabled": True,
    }
    payload = {
        "dashboard_title": "Логистика (Logistics)", "slug": DASHBOARD_SLUG, "css": "",
        "json_metadata": json.dumps(json_meta), "position_json": json.dumps(pos), "published": True,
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
