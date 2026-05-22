# superset/init/build_dashboard.py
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
        q = json.dumps({"page": page, "page_size": 100}, separators=(",", ":"))
        r = s.get(f"{BASE}/api/v1/{resource}/?q=(page:{page},page_size:100)")
        if r.status_code != 200:
            break
        result = r.json().get("result", [])
        out.extend(result)
        if len(result) < 100:
            break
        page += 1
    return out


def cleanup(s):
    for d in find_all(s, "dashboard"):
        if d.get("slug") == "production":
            s.delete(f"{BASE}/api/v1/dashboard/{d['id']}")
    chart_names = set(CHART_TITLES.values())
    for c in find_all(s, "chart"):
        if c.get("slice_name") in chart_names:
            s.delete(f"{BASE}/api/v1/chart/{c['id']}")
    ds_names = {"mart_production", "mart_wells_kpi", "mart_production_active", "oil_stations"}
    for d in find_all(s, "dataset"):
        if d.get("table_name") in ds_names and d.get("database", {}).get("database_name") == DB_NAME:
            s.delete(f"{BASE}/api/v1/dataset/{d['id']}")
    for db in find_all(s, "database"):
        if db.get("database_name") == DB_NAME:
            s.delete(f"{BASE}/api/v1/database/{db['id']}")


def create_database(s):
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


CHART_TITLES = {
    "prod_oil_by_day": "Суточная добыча нефти по скважинам",
    "prod_total_by_day": "Общая суточная добыча",
    "prod_top_wells": "Топ скважин по среднему дебиту",
    "prod_kpi_table": "KPI по скважинам",
    "prod_downtime": "% простоя оборудования",
    "prod_heatmap": "Добыча: скважина × день",
    "prod_temp_oil": "Влияние температуры на дебит",
    "prod_stations_map": "Станции нефтедобычи",
    "prod_kpi_total_oil": "Суммарная добыча, тонн",
    "prod_kpi_avg_oil": "Средний суточный дебит, тонн",
    "prod_kpi_downtime": "Средний простой, %",
}


def chart_params(slug, ds):
    p_active, p_kpi, p_station = ds["active"], ds["kpi"], ds["stations"]
    if slug == "prod_oil_by_day":
        return p_active, {
            "viz_type": "echarts_timeseries_line",
            "x_axis": "date",
            "time_grain_sqla": "P1D",
            "metrics": [metric("oil_ton", "SUM")],
            "groupby": ["well_name"],
            "x_axis_title": "Дата",
            "y_axis_title": "Нефть, тонн",
            "show_legend": True,
            "legendOrientation": "right",
            "color_scheme": "supersetColors",
            "row_limit": 10000,
        }
    if slug == "prod_total_by_day":
        return p_active, {
            "viz_type": "echarts_timeseries_bar",
            "x_axis": "date",
            "time_grain_sqla": "P1D",
            "metrics": [metric("oil_ton", "SUM")],
            "groupby": [],
            "x_axis_title": "Дата",
            "y_axis_title": "Нефть, тонн",
            "show_legend": False,
            "color_scheme": "supersetColors",
            "row_limit": 10000,
        }
    if slug == "prod_top_wells":
        return p_kpi, {
            "viz_type": "echarts_timeseries_bar",
            "x_axis": "well_name",
            "metrics": [metric("avg_oil_ton", "AVG")],
            "groupby": [],
            "orientation": "horizontal",
            "order_desc": True,
            "row_limit": 5,
            "show_legend": False,
            "x_axis_title": "Скважина",
            "y_axis_title": "Средний дебит",
            "color_scheme": "supersetColors",
        }
    if slug == "prod_downtime":
        return p_kpi, {
            "viz_type": "echarts_timeseries_bar",
            "x_axis": "well_name",
            "metrics": [metric("downtime_pct", "AVG")],
            "groupby": [],
            "order_desc": True,
            "row_limit": 100,
            "show_legend": False,
            "x_axis_title": "Скважина",
            "y_axis_title": "Простой, %",
            "color_scheme": "supersetColors",
        }
    if slug == "prod_kpi_table":
        return p_kpi, {
            "viz_type": "table",
            "query_mode": "raw",
            "all_columns": [
                "rank_by_oil", "well_name", "field_name", "region", "status",
                "avg_oil_ton", "total_oil_ton", "downtime_pct", "days_active",
            ],
            "order_by_cols": ['["rank_by_oil", true]'],
            "row_limit": 100,
            "conditional_formatting": [
                {"column": "downtime_pct", "operator": ">", "targetValue": 5, "colorScheme": "#e04355"},
                {"column": "rank_by_oil", "operator": "=", "targetValue": 1, "colorScheme": "#1fa8c9"},
            ],
        }
    if slug == "prod_heatmap":
        return p_active, {
            "viz_type": "heatmap",
            "all_columns_x": "well_name",
            "all_columns_y": "date",
            "metric": metric("oil_ton", "SUM"),
            "linear_color_scheme": "fire",
            "normalize_across": "heatmap",
            "xscale_interval": 1,
            "yscale_interval": 1,
            "left_margin": "auto",
            "bottom_margin": "auto",
            "sort_x_axis": "alpha_asc",
            "sort_y_axis": "alpha_asc",
            "y_axis_format": "SMART_NUMBER",
            "row_limit": 10000,
        }
    if slug == "prod_temp_oil":
        return p_active, {
            "viz_type": "bubble_v2",
            "entity": "well_name",
            "x": metric("temperature", "AVG"),
            "y": metric("oil_ton", "AVG"),
            "size": metric("oil_ton", "AVG", "size"),
            "row_limit": 1000,
            "x_axis_title": "Температура",
            "y_axis_title": "Дебит, тонн",
            "color_scheme": "supersetColors",
        }
    if slug == "prod_stations_map":
        return p_station, {
            "viz_type": "deck_scatter",
            "spatial": {"type": "latlong", "latCol": "latitude", "lonCol": "longitude"},
            "point_radius_fixed": {"type": "metric", "value": metric("oil_flow_per_day", "SUM")},
            "multiplier": 1,
            "point_unit": "square_m",
            "row_limit": 1000,
            "mapbox_style": "mapbox://styles/mapbox/light-v9",
            "viewport": {"longitude": 75, "latitude": 63, "zoom": 4},
            "color_picker": {"r": 255, "g": 140, "b": 0, "a": 1},
            "autozoom": True,
        }
    if slug == "prod_kpi_total_oil":
        return p_active, {
            "viz_type": "big_number_total",
            "metric": metric("oil_ton", "SUM"),
            "subheader": "октябрь 2025",
            "y_axis_format": "SMART_NUMBER",
        }
    if slug == "prod_kpi_avg_oil":
        return p_active, {
            "viz_type": "big_number_total",
            "metric": metric("oil_ton", "AVG"),
            "subheader": "на скважину в сутки",
            "y_axis_format": "SMART_NUMBER",
        }
    if slug == "prod_kpi_downtime":
        return p_kpi, {
            "viz_type": "big_number_total",
            "metric": metric("downtime_pct", "AVG"),
            "subheader": "по активным скважинам",
            "y_axis_format": ".2f",
        }
    raise ValueError(slug)


def create_chart(s, slug, ds_ids):
    ds_for_params = {
        "active": ds_ids["mart_production_active"],
        "kpi": ds_ids["mart_wells_kpi"],
        "stations": ds_ids["oil_stations"],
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


def _row(children, height):
    return {
        "type": "ROW",
        "id": f"ROW-{uuid.uuid4().hex[:8]}",
        "children": children,
        "meta": {"background": "BACKGROUND_TRANSPARENT"},
    }, height


def build_layout(chart_ids, components):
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

    rows = []
    header = add_markdown(components["header_md"], 12, 6)
    rows.append([header])
    rows.append([add_chart("prod_kpi_total_oil", 4, 14),
                 add_chart("prod_kpi_avg_oil", 4, 14),
                 add_chart("prod_kpi_downtime", 4, 14)])
    rows.append([add_chart("prod_oil_by_day", 12, 50)])
    rows.append([add_chart("prod_total_by_day", 6, 50),
                 add_chart("prod_downtime", 6, 50)])
    rows.append([add_chart("prod_kpi_table", 7, 50),
                 add_chart("prod_top_wells", 5, 50)])
    rows.append([add_chart("prod_heatmap", 6, 50),
                 add_chart("prod_temp_oil", 6, 50)])
    rows.append([add_chart("prod_stations_map", 12, 60)])

    for children in rows:
        row_id = f"ROW-{uuid.uuid4().hex[:8]}"
        pos[row_id] = {"type": "ROW", "id": row_id, "children": children,
                       "meta": {"background": "BACKGROUND_TRANSPARENT"}}
        pos["GRID_ID"]["children"].append(row_id)
        for ch in children:
            pos[ch]["parents"] = ["ROOT_ID", "GRID_ID", row_id]
    return pos


def native_filters(prod_ds_id):
    def flt(name, column, multi=True):
        return {
            "id": f"NATIVE_FILTER-{uuid.uuid4().hex[:8]}",
            "name": name,
            "filterType": "filter_select",
            "type": "NATIVE_FILTER",
            "targets": [{"datasetId": prod_ds_id, "column": {"name": column}}],
            "controlValues": {"multiSelect": multi, "enableEmptyFilter": False,
                              "searchAllOptions": False, "inverseSelection": False,
                              "defaultToFirstItem": False},
            "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
            "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": []},
            "description": "",
        }

    time_filter = {
        "id": f"NATIVE_FILTER-{uuid.uuid4().hex[:8]}",
        "name": "Период",
        "filterType": "filter_time",
        "type": "NATIVE_FILTER",
        "targets": [{"datasetId": prod_ds_id}],
        "controlValues": {},
        "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
        "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": []},
        "description": "",
    }
    return [time_filter, flt("Регион", "region"), flt("Статус", "status"),
            flt("Скважина", "well_name")]


def main():
    s = client()
    cleanup(s)

    db_id = create_database(s)
    ds_ids = {
        "mart_production": create_dataset(
            s, db_id, "mart_production", main_dttm="date",
            description="Суточная добыча по скважинам с фичами"),
        "mart_wells_kpi": create_dataset(
            s, db_id, "mart_wells_kpi",
            description="KPI и ранги скважин за период"),
        "mart_production_active": create_dataset(
            s, db_id, "mart_production_active",
            sql="SELECT * FROM marts.mart_production WHERE is_active = TRUE",
            main_dttm="date", description="Добыча только по активным скважинам"),
        "oil_stations": create_dataset(
            s, db_id, "oil_stations", schema="public",
            description="Станции нефтедобычи с координатами"),
    }
    print("datasets:", ds_ids)

    chart_ids = {}
    for slug in CHART_TITLES:
        cid = create_chart(s, slug, ds_ids)
        if cid:
            chart_ids[slug] = cid
            print(f"  chart ok: {slug} -> {cid}")
    print("charts created:", len(chart_ids), "/", len(CHART_TITLES))

    header_md = ("# Аналитика добычи нефти\n\n"
                 "Период: октябрь 2025. Источник: marts.mart_production.")
    pos = build_layout(chart_ids, {"header_md": header_md})

    json_meta = {
        "color_scheme": "supersetColors",
        "refresh_frequency": 0,
        "native_filter_configuration": native_filters(ds_ids["mart_production"]),
        "cross_filters_enabled": True,
    }
    payload = {
        "dashboard_title": "Добыча нефти (Production)",
        "slug": "production",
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
    print("dashboard ok: id", dash_id, "slug production")


if __name__ == "__main__":
    main()
