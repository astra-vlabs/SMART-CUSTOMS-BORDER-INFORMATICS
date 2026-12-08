import numpy as np
import pandas as pd
import pytest

from customs.pillars.anomaly import WEIGHTS, AnomalyModel
from customs.pillars.clearance import ClearanceModel
from customs.pillars.traffic import TrafficForecaster


@pytest.fixture(scope="module")
def clearance(frames, settings):
    return ClearanceModel(settings.sla_hours, settings.seed).fit(frames["train"], frames["val"])


@pytest.fixture(scope="module")
def anomaly(frames, settings):
    return AnomalyModel(settings.seed).fit(frames["train"])


# --- Pillar 1 --------------------------------------------------------------------------
def test_clearance_beats_mean_baseline(clearance, frames):
    m = clearance.evaluate(frames["test"])
    assert m["regression"]["mae_hours"] < m["regression"]["baseline_mae_hours"]
    assert m["regression"]["r2"] > 0.4
    assert m["survival"]["c_index"] > 0.7


def test_sla_probability_is_conditional_on_elapsed_time(clearance, frames, settings):
    open_ = frames["all"][~frames["all"]["cleared"]]
    pred = clearance.predict(open_, now=settings.now)
    assert pred["p_within_sla"].between(0, 1).all()
    breached = pred["elapsed_hours"] >= settings.sla_hours
    assert (pred.loc[breached, "p_within_sla"] == 0).all()


def test_clearance_explanations_fold_cyclical_features(clearance, frames):
    expl = clearance.explain(frames["test"].head(3), top=20)
    features = {e["feature"] for e in expl[0]}
    assert "time_of_day" in features and "hour_sin" not in features


def test_clearance_shap_is_additive(clearance, frames):
    rows = frames["test"].head(5)
    expl = clearance.explain(rows, top=100)
    pred = np.log(clearance.predict(rows)["expected_hours"].to_numpy())
    base = clearance.explainer.expected_value
    for e, p in zip(expl, pred):
        assert sum(i["shap"] for i in e) + base == pytest.approx(p, abs=1e-4)


# --- Pillar 2 --------------------------------------------------------------------------
def test_hybrid_detects_fraud(anomaly, frames):
    m = anomaly.evaluate(frames["test"])
    assert m["auc_roc"]["hybrid"] > 0.9
    assert m["high_tier"]["precision"] > 3 * m["fraud_rate"]


def test_risk_is_exact_weighted_sum(anomaly, frames):
    s = anomaly.score(frames["test"])
    expected = sum(w * s[k] for k, w in WEIGHTS.items())
    np.testing.assert_allclose(s["risk"], expected)
    assert set(s["tier"]) <= {"high", "medium", "low"}


def test_network_finds_planted_ring(anomaly):
    rings = anomaly.rings()
    assert rings, "expected at least one candidate ring"
    roles = {m["role"] for m in rings[0]["members"]}
    assert roles == {"agent", "supplier"}


def test_undervaluation_gets_a_plain_language_reason(anomaly, frames):
    test = frames["test"]
    row = test[test["fraud_type"] == "undervaluation"].head(1)
    expl = anomaly.explain(row, anomaly.score(row))[0]
    assert any("below" in r for r in expl["reasons"])
    assert sum(c["contribution"] for c in expl["components"]) == pytest.approx(anomaly.score(row)["risk"].iloc[0])


# --- Pillar 3 --------------------------------------------------------------------------
def test_traffic_forecast_shape_and_intervals(world, settings):
    series = world.arrivals["trucks"].astype(float)
    f = TrafficForecaster(world.holidays, settings.forecast_horizon_hours, settings.seed)
    bt = f.backtest(series, n_origins=5)
    assert set(bt["tier"]) == {"1–6 h", "7–24 h", "25–72 h"}
    fc = f.forecast(series)
    assert len(fc) == settings.forecast_horizon_hours
    assert fc.index[0] == series.index[-1] + pd.Timedelta(hours=1)
    assert (fc["lower"] <= fc["forecast"]).all() and (fc["forecast"] <= fc["upper"]).all()
    assert (fc["lanes"] >= 1).all()
