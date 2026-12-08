"""Shared feature engineering and chronological splitting used by all pillars."""

import numpy as np
import pandas as pd

from customs.config import SETTINGS


def chronological_split(times: pd.Series, fractions=SETTINGS.split) -> pd.Series:
    """Label rows train/val/test by time order. Random splits would leak the future into the past."""
    train_end = times.quantile(fractions[0])
    val_end = times.quantile(fractions[0] + fractions[1])
    return pd.Series(
        np.select([times <= train_end, times <= val_end], ["train", "val"], "test"), index=times.index
    )


def cyclical(values: pd.Series, period: int, prefix: str) -> pd.DataFrame:
    angle = 2 * np.pi * values / period
    return pd.DataFrame({f"{prefix}_sin": np.sin(angle), f"{prefix}_cos": np.cos(angle)}, index=values.index)


def declaration_features(decl: pd.DataFrame, benchmarks: pd.DataFrame, hs: pd.DataFrame) -> pd.DataFrame:
    """Declaration-level features shared by the clearance and anomaly pillars."""
    df = decl.copy()
    ts = df["submitted_at"]
    df = df.join(cyclical(ts.dt.hour + ts.dt.minute / 60, 24, "hour")).join(cyclical(ts.dt.dayofweek, 7, "dow"))
    df["is_weekend"] = (ts.dt.dayofweek >= 5).astype(int)
    df["is_night"] = ((ts.dt.hour < 6) | (ts.dt.hour >= 20)).astype(int)
    df["is_month_end"] = ((ts.dt.days_in_month - ts.dt.day) < 3).astype(int)

    df["hs_complexity"] = df["hs_code"].map(hs.set_index("hs_code")["complexity"]).astype(float)
    df["inspection_flag"] = df["inspection_flag"].astype(int)

    bench = benchmarks.rename(columns={"date": "_day"})
    df["_day"] = ts.dt.normalize()
    df = df.merge(bench, on=["_day", "hs_code"], how="left").drop(columns="_day")

    df["unit_value_usd_per_kg"] = df["declared_value_usd"] / df["declared_weight_kg"]
    df["price_ratio"] = df["unit_value_usd_per_kg"] / df["benchmark_usd_per_kg"]
    df["log_price_ratio"] = np.log(df["price_ratio"])
    df["weight_discrepancy"] = df["weighbridge_weight_kg"] / df["declared_weight_kg"] - 1
    df["log_value_per_kg"] = np.log(df["unit_value_usd_per_kg"])
    return df


def psi(expected: np.ndarray, actual: np.ndarray, bins: int = 10) -> float:
    """Population stability index — the drift signal that would trigger retraining (MLOps layer)."""
    expected, actual = np.asarray(expected, float), np.asarray(actual, float)
    edges = np.unique(np.quantile(expected, np.linspace(0, 1, bins + 1)))
    if len(edges) < 3:
        return 0.0
    edges[0], edges[-1] = -np.inf, np.inf
    e = np.histogram(expected, edges)[0] / len(expected)
    a = np.histogram(actual, edges)[0] / len(actual)
    e, a = np.clip(e, 1e-4, None), np.clip(a, 1e-4, None)
    return float(np.sum((a - e) * np.log(a / e)))
