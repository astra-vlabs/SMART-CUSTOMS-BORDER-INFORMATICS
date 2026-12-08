"""Pillar 1 — clearance time prediction.

Two complementary views of the same question:
* point estimate: LightGBM on log clearance hours (cleared declarations only)
* time-to-event: Cox proportional hazards on all declarations, censored ones included,
  giving P(clear within SLA) — conditional on time already elapsed for open declarations.
"""

import lightgbm as lgb
import numpy as np
import pandas as pd
import shap
from lifelines import CoxPHFitter
from lifelines.utils import concordance_index
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

from customs.config import SETTINGS

FEATURES = {
    "hs_complexity": "HS code complexity",
    "inspection_flag": "Physical inspection (red lane)",
    "doc_completeness": "Document completeness",
    "importer_compliance": "Importer compliance history",
    "queue_length": "Queue length at submission",
    "agent_mean_hours": "Agent's typical clearance time",
    "hour_sin": "Time of day (sin)",
    "hour_cos": "Time of day (cos)",
    "dow_sin": "Day of week (sin)",
    "dow_cos": "Day of week (cos)",
    "is_weekend": "Weekend submission",
    "is_night": "Night submission",
    "is_month_end": "Month-end rush",
}


LABELS = {"time_of_day": "Time of submission", "day_of_week": "Day of week"}


class ClearanceModel:
    def __init__(self, sla_hours: float = SETTINGS.sla_hours, seed: int = SETTINGS.seed):
        self.sla_hours = sla_hours
        self.seed = seed

    def _with_agent_encoding(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        out["agent_mean_hours"] = out["agent_id"].map(self.agent_means).fillna(self.global_mean_hours)
        return out

    def fit(self, train: pd.DataFrame, val: pd.DataFrame) -> "ClearanceModel":
        # Agent target encoding from the training period only (smoothed toward the global mean).
        cleared = train[train["cleared"]]
        self.global_mean_hours = float(cleared["clearance_hours"].mean())
        stats = cleared.groupby("agent_id")["clearance_hours"].agg(["sum", "count"])
        m = 20
        self.agent_means = (stats["sum"] + m * self.global_mean_hours) / (stats["count"] + m)

        tr = self._with_agent_encoding(cleared)
        va = self._with_agent_encoding(val[val["cleared"]])
        self.gbm = lgb.LGBMRegressor(
            n_estimators=2000, learning_rate=0.03, num_leaves=31, min_child_samples=40,
            subsample=0.8, subsample_freq=1, colsample_bytree=0.9, random_state=self.seed, verbose=-1,
        )
        self.gbm.fit(
            tr[list(FEATURES)], np.log(tr["clearance_hours"]),
            eval_X=va[list(FEATURES)], eval_y=np.log(va["clearance_hours"]),
            callbacks=[lgb.early_stopping(100, verbose=False)],
        )
        self.explainer = shap.TreeExplainer(self.gbm)

        # Survival model sees censored declarations too — that is its whole point.
        surv = self._with_agent_encoding(train)
        x = surv[list(FEATURES)]
        self.mu, self.sd = x.mean(), x.std().replace(0, 1)
        cox_df = ((x - self.mu) / self.sd).assign(
            duration=surv["clearance_hours"].clip(lower=0.01), event=surv["cleared"].astype(int)
        )
        self.cox = CoxPHFitter(penalizer=0.01).fit(cox_df, duration_col="duration", event_col="event")
        return self

    def _cox_x(self, df: pd.DataFrame) -> pd.DataFrame:
        return (df[list(FEATURES)] - self.mu) / self.sd

    def predict(self, df: pd.DataFrame, now: pd.Timestamp | None = None) -> pd.DataFrame:
        """Expected clearance hours and P(clear within SLA).

        With ``now`` given, open declarations get the conditional probability
        P(T <= SLA | T > elapsed) and the SLA is marked breached once elapsed passes it.
        """
        x = self._with_agent_encoding(df)
        expected = np.exp(self.gbm.predict(x[list(FEATURES)]))
        cx = self._cox_x(x)
        elapsed = np.zeros(len(df))
        if now is not None:
            elapsed = np.clip((now - df["submitted_at"]).dt.total_seconds().to_numpy() / 3600, 0, None)
        s_sla = self.cox.predict_survival_function(cx, times=[self.sla_hours]).to_numpy()[0]
        s_elapsed = np.array([
            self.cox.predict_survival_function(cx.iloc[[i]], times=[e]).to_numpy()[0, 0] if e > 0 else 1.0
            for i, e in enumerate(elapsed)
        ]) if now is not None else np.ones(len(df))
        p_sla = np.where(elapsed >= self.sla_hours, 0.0, 1 - s_sla / np.clip(s_elapsed, 1e-9, None))
        return pd.DataFrame(
            {"expected_hours": expected, "p_within_sla": np.clip(p_sla, 0, 1), "elapsed_hours": elapsed},
            index=df.index,
        )

    def explain(self, df: pd.DataFrame, top: int = 6) -> list[list[dict]]:
        """Per-declaration SHAP attributions. Effects are multiplicative on expected hours."""
        x = self._with_agent_encoding(df)[list(FEATURES)]
        values = pd.DataFrame(self.explainer.shap_values(x), columns=list(FEATURES), index=x.index)
        # SHAP is additive, so each cyclical sin/cos pair folds exactly into one readable attribution.
        values["time_of_day"] = values.pop("hour_sin") + values.pop("hour_cos")
        values["day_of_week"] = values.pop("dow_sin") + values.pop("dow_cos")
        ts = df["submitted_at"]
        shown = x.drop(columns=["hour_sin", "hour_cos", "dow_sin", "dow_cos"]).assign(
            time_of_day=ts.dt.strftime("%H:%M"), day_of_week=ts.dt.day_name()
        )
        out = []
        for (_, row), (_, sv) in zip(shown.iterrows(), values.iterrows()):
            items = [
                {
                    "feature": f,
                    "label": LABELS.get(f, FEATURES.get(f)),
                    "value": _display(f, row[f]),
                    "shap": float(s),
                    "effect_pct": float(np.expm1(s) * 100),
                }
                for f, s in sv.items()
            ]
            items.sort(key=lambda d: abs(d["shap"]), reverse=True)
            out.append(items[:top])
        return out

    def evaluate(self, test: pd.DataFrame) -> dict:
        x = self._with_agent_encoding(test)
        done = x[x["cleared"]]
        pred = np.exp(self.gbm.predict(done[list(FEATURES)]))
        y = done["clearance_hours"]
        baseline = np.full(len(y), self.global_mean_hours)
        risk = self.cox.predict_partial_hazard(self._cox_x(x)).to_numpy()
        return {
            "regression": {
                "model": "LightGBM (log hours)",
                "n": int(len(done)),
                "mae_hours": float(mean_absolute_error(y, pred)),
                "rmse_hours": float(np.sqrt(mean_squared_error(y, pred))),
                "r2": float(r2_score(y, pred)),
                "baseline_mae_hours": float(mean_absolute_error(y, baseline)),
            },
            "survival": {
                "model": "Cox proportional hazards",
                "n": int(len(x)),
                "censored": int((~x["cleared"]).sum()),
                "c_index": float(concordance_index(x["clearance_hours"], -risk, x["cleared"])),
                "c_index_gbm": float(
                    concordance_index(x["clearance_hours"], np.exp(self.gbm.predict(x[list(FEATURES)])), x["cleared"])
                ),
            },
        }


def _display(feature: str, value) -> str:
    if isinstance(value, str):
        return value
    if feature in ("inspection_flag", "is_weekend", "is_night", "is_month_end"):
        return "yes" if value >= 0.5 else "no"
    if feature in ("doc_completeness", "importer_compliance"):
        return f"{value:.0%}"
    if feature == "agent_mean_hours":
        return f"{value:.1f} h"
    if feature == "queue_length":
        return f"{value:.0f} trucks"
    if feature == "hs_complexity":
        return f"{value:.0f} / 5"
    return f"{value:.2f}"
