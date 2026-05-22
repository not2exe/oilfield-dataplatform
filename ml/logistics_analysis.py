# ml/logistics_analysis.py
import logging

import pandas as pd
from scipy.stats import kruskal, pearsonr, spearmanr
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LinearRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sqlalchemy import Boolean, text

from ml.dataset import get_engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("ml.logistics")

MART_SCHEMA = "marts"

NUMERIC_FACTORS = ["distance_km", "volume_ton", "cost_usd", "driver_experience"]
CATEGORICAL_FACTORS = ["weather_category", "driver_name", "source"]
REGRESSION_CATEGORICAL = ["weather_category", "product_type", "source", "driver_name"]
REGRESSION_NUMERIC = ["distance_km", "volume_ton", "driver_experience"]

DISTANCE_BINS = [0, 120, 160, 200, float("inf")]
DISTANCE_LABELS = ["0-120", "120-160", "160-200", "200+"]
COST_TOLERANCE = 1.10
DELAY_RATE_THRESHOLD = 50.0


def _write_mart(engine, df, name, primary_key, dtype=None):
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {MART_SCHEMA}"))
        df.to_sql(name, conn, schema=MART_SCHEMA, if_exists="replace", index=False,
                  method="multi", dtype=dtype or {})
        conn.execute(text(f"ALTER TABLE {MART_SCHEMA}.{name} ADD PRIMARY KEY ({primary_key})"))
    logger.info("%s.%s: %d rows", MART_SCHEMA, name, len(df))


def load_logistics(engine):
    df = pd.read_sql("SELECT * FROM marts.mart_logistics", engine)
    df["date"] = pd.to_datetime(df["date"])
    drivers = pd.read_sql("SELECT driver_id, region, experience_years FROM public.drivers", engine)
    return df, drivers


def compute_correlations(df):
    rows = []
    for factor in NUMERIC_FACTORS:
        pr, pp = pearsonr(df["delay_hours"], df[factor])
        sr, sp = spearmanr(df["delay_hours"], df[factor])
        rows.append({"factor": factor, "pearson": pr, "pearson_p": pp,
                     "spearman": sr, "spearman_p": sp})
    return pd.DataFrame(rows).sort_values("pearson", key=lambda s: s.abs(), ascending=False)


def compute_kruskal(df):
    rows = []
    for factor in CATEGORICAL_FACTORS:
        groups = [g["delay_hours"].to_numpy() for _, g in df.groupby(factor)]
        stat, p = kruskal(*groups)
        rows.append({"factor": factor, "h_stat": stat, "p_value": p, "n_groups": len(groups)})
    return pd.DataFrame(rows)


def fit_delay_regression(df):
    pre = ColumnTransformer([
        ("onehot", OneHotEncoder(drop="first", sparse_output=False), REGRESSION_CATEGORICAL),
        ("scale", StandardScaler(), REGRESSION_NUMERIC),
    ])
    model = Pipeline([("pre", pre), ("reg", LinearRegression())])
    model.fit(df[REGRESSION_CATEGORICAL + REGRESSION_NUMERIC], df["delay_hours"])

    names = model.named_steps["pre"].get_feature_names_out()
    coefs = model.named_steps["reg"].coef_
    factors = pd.DataFrame({
        "factor": [n.split("__", 1)[1] if "__" in n else n for n in names],
        "coefficient": coefs,
    })
    factors["abs_coefficient"] = factors["coefficient"].abs()
    factors = factors.sort_values("abs_coefficient", ascending=False).reset_index(drop=True)
    factors["rank"] = factors.index + 1
    return factors, model


def build_driver_kpi(df, drivers):
    kpi = df.groupby(["driver_id", "driver_name"]).agg(
        deliveries_count=("delivery_id", "count"),
        total_volume_ton=("volume_ton", "sum"),
        total_cost_usd=("cost_usd", "sum"),
        avg_distance_km=("distance_km", "mean"),
        avg_delay_hours=("delay_hours", "mean"),
        on_time_pct=("delay_hours", lambda s: 100 * (s == 0).mean()),
        avg_cost_per_km=("cost_per_km", "mean"),
        avg_cost_per_ton=("cost_per_ton", "mean"),
        delayed_count=("is_delayed", "sum"),
    ).reset_index()
    kpi = kpi.merge(drivers, on="driver_id", how="left")
    kpi["delayed_count"] = kpi["delayed_count"].astype(int)
    kpi["rank_by_on_time"] = kpi["on_time_pct"].rank(method="dense", ascending=False).astype(int)
    cols = [
        "driver_id", "driver_name", "region", "experience_years", "deliveries_count",
        "total_volume_ton", "total_cost_usd", "avg_distance_km", "avg_delay_hours",
        "on_time_pct", "avg_cost_per_km", "avg_cost_per_ton", "delayed_count", "rank_by_on_time",
    ]
    return kpi[cols].sort_values("rank_by_on_time").reset_index(drop=True)


def build_route_kpi(df):
    grouped = df.groupby(["source", "destination"])
    kpi = grouped.agg(
        deliveries_count=("delivery_id", "count"),
        avg_distance_km=("distance_km", "mean"),
        avg_cost_usd=("cost_usd", "mean"),
        avg_cost_per_km=("cost_per_km", "mean"),
        avg_delay_hours=("delay_hours", "mean"),
        delay_rate=("is_delayed", lambda s: 100 * s.mean()),
        total_volume_ton=("volume_ton", "sum"),
    ).reset_index()
    mode_weather = (
        grouped["weather_conditions"].agg(lambda s: s.mode().iloc[0])
        .reset_index(name="most_common_weather")
    )
    kpi = kpi.merge(mode_weather, on=["source", "destination"])
    return kpi


def build_weather_impact(df):
    impact = df.groupby(["weather_category", "weather_conditions"]).agg(
        deliveries_count=("delivery_id", "count"),
        avg_delay_hours=("delay_hours", "mean"),
        median_delay_hours=("delay_hours", "median"),
        delay_rate=("is_delayed", lambda s: 100 * s.mean()),
        avg_cost_per_km=("cost_per_km", "mean"),
    ).reset_index()
    return impact


def _recommend(row):
    if row["cost_outlier"] and row["delay_outlier"]:
        return "Пересмотреть маршрут целиком"
    if row["cost_outlier"]:
        return "Оптимизировать стоимость (топливо/контракт)"
    if row["delay_outlier"]:
        return "Проверить логистику / погодное окно"
    return "В норме"


def build_route_recommendations(route_kpi):
    r = route_kpi.copy()
    r["distance_bucket"] = pd.cut(
        r["avg_distance_km"], bins=DISTANCE_BINS, labels=DISTANCE_LABELS, right=False
    )
    benchmark = r.groupby("distance_bucket", observed=True)["avg_cost_per_km"].transform("median")
    r["benchmark_cost_per_km"] = benchmark
    r["cost_outlier"] = r["avg_cost_per_km"] > COST_TOLERANCE * benchmark
    r["delay_outlier"] = r["delay_rate"] > DELAY_RATE_THRESHOLD
    r["recommendation"] = r.apply(_recommend, axis=1)
    r["distance_bucket"] = r["distance_bucket"].astype(str)
    cols = [
        "source", "destination", "deliveries_count", "avg_distance_km", "avg_delay_hours",
        "avg_cost_per_km", "delay_rate", "distance_bucket", "benchmark_cost_per_km",
        "cost_outlier", "delay_outlier", "recommendation",
    ]
    return r[cols]


def run_analysis(engine=None, save=True):
    engine = engine or get_engine()
    df, drivers = load_logistics(engine)

    correlations = compute_correlations(df)
    kruskal_tests = compute_kruskal(df)
    delay_factors, _ = fit_delay_regression(df)
    driver_kpi = build_driver_kpi(df, drivers)
    route_kpi = build_route_kpi(df)
    weather_impact = build_weather_impact(df)
    recommendations = build_route_recommendations(route_kpi)

    if save:
        _write_mart(engine, delay_factors, "mart_delay_factors", "factor")
        _write_mart(engine, driver_kpi, "mart_driver_kpi", "driver_id")
        _write_mart(engine, route_kpi, "mart_route_kpi", "source, destination")
        _write_mart(engine, weather_impact, "mart_weather_impact", "weather_conditions")
        _write_mart(
            engine, recommendations, "mart_route_recommendations", "source, destination",
            dtype={"cost_outlier": Boolean(), "delay_outlier": Boolean()},
        )

    return {
        "correlations": correlations,
        "kruskal": kruskal_tests,
        "delay_factors": delay_factors,
        "driver_kpi": driver_kpi,
        "route_kpi": route_kpi,
        "weather_impact": weather_impact,
        "recommendations": recommendations,
    }


def main():
    results = run_analysis()
    logger.info("Pearson/Spearman корреляции с delay_hours:\n%s",
                results["correlations"].to_string(index=False))
    logger.info("Kruskal-Wallis по категориям:\n%s", results["kruskal"].to_string(index=False))
    logger.info("Топ-факторы регрессии:\n%s",
                results["delay_factors"].head(8).to_string(index=False))
    flagged = results["recommendations"]
    flagged = flagged[flagged["recommendation"] != "В норме"]
    logger.info("Маршрутов с рекомендациями: %d из %d",
                len(flagged), len(results["recommendations"]))


if __name__ == "__main__":
    main()
