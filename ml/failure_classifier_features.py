# ml/failure_classifier_features.py
import pandas as pd

from ml.dataset import get_engine

FAILURE_HORIZON_H = 24
TARGET_COLUMN = "will_fail_24h"
CONTEXT_COLUMNS = ["pump_id", "timestamp", "well_id"]

BASE_FEATURES = [
    "temperature",
    "vibration",
    "current",
    "rpm",
    "pressure",
    "z_temperature",
    "z_vibration",
    "z_current",
    "z_rpm",
]
ROLLING_FEATURES = [
    "temp_rolling_mean_6h",
    "temp_rolling_std_6h",
    "vibration_rolling_mean_6h",
    "vibration_rolling_std_6h",
    "vibration_diff_3h",
    "current_rolling_mean_6h",
]
FEATURE_COLUMNS = BASE_FEATURES + ROLLING_FEATURES


def engineer_features(df):
    """Add deterministic 6h rolling features per pump; identical on train and inference.

    Sensor data is regular hourly per pump, so the 3-hour vibration delta is a
    3-row shift. Leading NaN from rolling std and the lag are back-filled inside
    each pump (the failure class sits at the end of every series, so back-fill
    never overwrites a positive label).
    """
    df = df.sort_values(["pump_id", "timestamp"]).reset_index(drop=True)
    parts = []
    for _, grp in df.groupby("pump_id", sort=True):
        g = grp.set_index("timestamp").sort_index()
        g["temp_rolling_mean_6h"] = g["temperature"].rolling("6h").mean()
        g["temp_rolling_std_6h"] = g["temperature"].rolling("6h").std()
        g["vibration_rolling_mean_6h"] = g["vibration"].rolling("6h").mean()
        g["vibration_rolling_std_6h"] = g["vibration"].rolling("6h").std()
        g["current_rolling_mean_6h"] = g["current"].rolling("6h").mean()
        g["vibration_diff_3h"] = g["vibration"] - g["vibration"].shift(3)
        parts.append(g.reset_index())
    out = pd.concat(parts, ignore_index=True)
    out[ROLLING_FEATURES] = out.groupby("pump_id")[ROLLING_FEATURES].bfill().fillna(0.0)
    out = out.sort_values(["pump_id", "timestamp"]).reset_index(drop=True)

    assert not out[FEATURE_COLUMNS].isna().any().any(), "engineered features contain NaN"
    return out


def build_failure_dataset(engine=None):
    engine = engine or get_engine()
    df = pd.read_sql("SELECT * FROM marts.mart_pump_health", engine)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = engineer_features(df)
    df[TARGET_COLUMN] = (
        df["hours_to_failure"].notna() & (df["hours_to_failure"] <= FAILURE_HORIZON_H)
    ).astype(int)
    assert "hours_to_failure" not in FEATURE_COLUMNS, "target source leaked into features"
    return df
