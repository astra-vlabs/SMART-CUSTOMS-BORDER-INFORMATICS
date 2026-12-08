"""Pillar 3 — cross-border traffic forecasting (hourly truck arrivals, 72 hours ahead).

Every model is benchmarked on a rolling-origin backtest, per horizon band:
* seasonal naive — same hour last week
* Holt-Winters   — additive weekly seasonality (statistical baseline)
* LightGBM       — calendar + holiday covariates and weekly lags (ML model)

Tiered deployment: the served forecast uses, for each horizon band, whichever model
won that band in the backtest. Deep models (LSTM/TFT) plug in here as further candidates.
"""

import warnings

import lightgbm as lgb
import numpy as np
import pandas as pd
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from customs.config import SETTINGS
from customs.features import cyclical

BANDS = [("1–6 h", 1, 6), ("7–24 h", 7, 24), ("25–72 h", 25, 72)]
MODEL_LABELS = {"seasonal_naive": "Seasonal naive", "holt_winters": "Holt-Winters", "lightgbm": "LightGBM"}
LAGS = (168, 336, 504)  # all >= horizon, so one direct model covers the whole 72 h


def band_of(h: int) -> str:
    return next(name for name, lo, hi in BANDS if lo <= h <= hi)


def design_matrix(series: pd.Series, index: pd.DatetimeIndex, holidays: pd.DataFrame) -> pd.DataFrame:
    """Covariates for ``index``; ``series`` supplies lags and may end before ``index`` does."""
    hol = set(holidays["date"])
    day = index.normalize()
    x = pd.DataFrame(index=index)
    x["hour"] = index.hour
    x["dow"] = index.dayofweek
    x = x.join(cyclical(pd.Series(index.hour, index=index), 24, "hour"))
    x["is_holiday"] = [d in hol for d in day]
    x["is_pre_holiday"] = [(d + pd.Timedelta(days=1)) in hol for d in day]
    x["days_to_month_end"] = (index.days_in_month - index.day).to_numpy()
    for lag in LAGS:
        x[f"lag_{lag}"] = series.reindex(index - pd.Timedelta(hours=lag)).to_numpy()
    x["lag_mean"] = x[[f"lag_{lag}" for lag in LAGS]].mean(axis=1)
    return x.astype(float)


class TrafficForecaster:
    def __init__(self, holidays: pd.DataFrame, horizon: int = SETTINGS.forecast_horizon_hours, seed: int = SETTINGS.seed):
        self.holidays = holidays
        self.horizon = horizon
        self.seed = seed

    # --- individual models -------------------------------------------------------------
    def _fit_gbm(self, history: pd.Series) -> lgb.LGBMRegressor:
        x = design_matrix(history, history.index, self.holidays)
        ok = x.notna().all(axis=1)
        model = lgb.LGBMRegressor(
            objective="poisson", n_estimators=500, learning_rate=0.04, num_leaves=31,
            min_child_samples=20, random_state=self.seed, verbose=-1,
        )
        return model.fit(x[ok], history[ok])

    def _forecast_all(self, history: pd.Series, gbm: lgb.LGBMRegressor) -> pd.DataFrame:
        future = pd.date_range(history.index[-1] + pd.Timedelta(hours=1), periods=self.horizon, freq="h")
        out = pd.DataFrame(index=future)
        out["seasonal_naive"] = history.reindex(future - pd.Timedelta(hours=168)).to_numpy()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            hw = ExponentialSmoothing(
                history.iloc[-24 * 7 * 6:].astype(float), trend=None, seasonal="add", seasonal_periods=168
            ).fit()
        out["holt_winters"] = np.clip(hw.forecast(self.horizon).to_numpy(), 0, None)
        out["lightgbm"] = gbm.predict(design_matrix(history, future, self.holidays))
        out["h"] = np.arange(1, self.horizon + 1)
        return out

    # --- backtest & tier selection ------------------------------------------------------
    def backtest(self, series: pd.Series, n_origins: int = 21) -> dict:
        """Daily origins over the last ``n_origins`` days; GBM is trained strictly before the window."""
        last_origin = series.index[-1] - pd.Timedelta(hours=self.horizon)
        origins = [last_origin - pd.Timedelta(days=i) for i in range(n_origins)][::-1]
        gbm = self._fit_gbm(series[: origins[0]])
        rows = []
        for origin in origins:
            fc = self._forecast_all(series[:origin], gbm)
            fc["actual"] = series.reindex(fc.index).to_numpy()
            rows.append(fc)
        bt = pd.concat(rows)
        bt["band"] = bt["h"].map(band_of)

        metrics = []
        for band, grp in bt.groupby("band", sort=False):
            for m in MODEL_LABELS:
                err = grp[m] - grp["actual"]
                nz = grp["actual"] > 0
                metrics.append({
                    "band": band, "model": m, "label": MODEL_LABELS[m],
                    "mape": float((err[nz].abs() / grp["actual"][nz]).mean() * 100),
                    "rmse": float(np.sqrt((err**2).mean())),
                })
        metrics_df = pd.DataFrame(metrics)
        self.tier = metrics_df.loc[metrics_df.groupby("band")["rmse"].idxmin()].set_index("band")["model"].to_dict()

        # Empirical 80% interval per band from the winning model's backtest residuals.
        self.intervals = {}
        for band, grp in bt.groupby("band"):
            resid = grp["actual"] - grp[self.tier[band]]
            self.intervals[band] = (float(resid.quantile(0.10)), float(resid.quantile(0.90)))
        return {"origins": len(origins), "metrics": metrics, "tier": self.tier}

    def forecast(self, series: pd.Series) -> pd.DataFrame:
        """72 h forecast from the end of ``series`` using the tiered model choice."""
        gbm = self._fit_gbm(series)
        self.gbm = gbm
        fc = self._forecast_all(series, gbm)
        fc["band"] = fc["h"].map(band_of)
        fc["model"] = fc["band"].map(self.tier)
        fc["forecast"] = [row[row["model"]] for _, row in fc.iterrows()]
        fc["lower"] = np.clip(fc["forecast"] + fc["band"].map(lambda b: self.intervals[b][0]), 0, None)
        fc["upper"] = fc["forecast"] + fc["band"].map(lambda b: self.intervals[b][1])
        fc["lanes"] = np.maximum(1, np.ceil(fc["upper"] / SETTINGS.trucks_per_lane_per_hour)).astype(int)
        return fc[["h", "band", "model", "forecast", "lower", "upper", "lanes"]]
