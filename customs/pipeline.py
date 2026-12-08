"""End-to-end pipeline: ingest -> quality-check -> features -> model -> explain -> serve.

Run ``python -m customs.pipeline`` to (re)build ``artifacts/snapshot.json``, the single
document the Customs Command Dashboard is served from.
"""

import json
import os
import time

import numpy as np
import pandas as pd

from customs.config import ARTIFACTS_DIR, SETTINGS, Settings
from customs.data.synthetic import generate
from customs.features import chronological_split, declaration_features, psi
from customs.pillars.anomaly import WEIGHTS, AnomalyModel, add_history_ratio
from customs.pillars.clearance import ClearanceModel
from customs.pillars.traffic import TrafficForecaster
from customs.quality import run_checks

DRIFT_FEATURES = ["queue_length", "doc_completeness", "log_price_ratio", "weight_discrepancy", "importer_compliance"]
PSI_ALERT = 0.2


def build_snapshot(settings: Settings = SETTINGS, log=print) -> dict:
    t0 = time.perf_counter()
    now = settings.now

    log("1/6 ingest (synthetic)")
    world = generate(settings)
    decl, arrivals = world.declarations, world.arrivals

    log("2/6 data-quality checks")
    quality = run_checks(decl, arrivals, now)

    log("3/6 feature engineering")
    df = add_history_ratio(declaration_features(decl, world.benchmarks, world.hs))
    df["split"] = chronological_split(df["submitted_at"], settings.split)
    train, val, test = (df[df["split"] == s] for s in ("train", "val", "test"))

    log("4/6 clearance model (LightGBM + Cox PH)")
    clearance = ClearanceModel(settings.sla_hours, settings.seed).fit(train, val)
    clearance_metrics = clearance.evaluate(test)

    log("5/6 anomaly model (outlier + price + network)")
    anomaly = AnomalyModel(settings.seed).fit(train)
    anomaly_metrics = anomaly.evaluate(test)

    log("6/6 traffic forecaster (backtest + 72 h forecast)")
    series = arrivals["trucks"].astype(float)
    forecaster = TrafficForecaster(world.holidays, settings.forecast_horizon_hours, settings.seed)
    traffic_backtest = forecaster.backtest(series)
    forecast = forecaster.forecast(series)

    # --- Open declarations: the live risk queue and clearance timeline.
    open_ = df[~df["cleared"]].copy()
    pred = clearance.predict(open_, now=now)
    scores = anomaly.score(open_)
    clear_expl = clearance.explain(open_)
    anom_expl = anomaly.explain(open_, scores)
    hs_desc = world.hs.set_index("hs_code")["description"]

    queue, details = [], {}
    for i, (idx, row) in enumerate(open_.iterrows()):
        p, s = pred.loc[idx], scores.loc[idx]
        expected_at = row["submitted_at"] + pd.Timedelta(hours=float(p["expected_hours"]))
        item = {
            "decl_id": row["decl_id"],
            "submitted_at": row["submitted_at"].isoformat(),
            "hs_code": row["hs_code"],
            "hs_description": hs_desc[row["hs_code"]],
            "origin": row["origin_country"],
            "agent_id": row["agent_id"],
            "importer_id": row["importer_id"],
            "supplier_id": row["supplier_id"],
            "declared_value_usd": float(row["declared_value_usd"]),
            "declared_weight_kg": float(row["declared_weight_kg"]),
            "inspection": bool(row["inspection_flag"]),
            "risk": round(float(s["risk"]), 4),
            "tier": s["tier"],
            "elapsed_hours": round(float(p["elapsed_hours"]), 2),
            "expected_hours": round(float(p["expected_hours"]), 2),
            "expected_clear_at": expected_at.isoformat(),
            "p_within_sla": round(float(p["p_within_sla"]), 4),
            "overdue": bool(p["elapsed_hours"] > p["expected_hours"]),
        }
        queue.append(item)
        details[row["decl_id"]] = item | {"clearance_explanation": clear_expl[i], "risk_explanation": anom_expl[i]}
    queue.sort(key=lambda d: -d["risk"])

    # --- MLOps: drift between the training period and the last 14 days.
    recent = df[df["submitted_at"] >= now - pd.Timedelta(days=14)]
    drift = [
        {"feature": f, "psi": round(psi(train[f], recent[f]), 4), "alert": psi(train[f], recent[f]) > PSI_ALERT}
        for f in DRIFT_FEATURES
    ]
    recent_hours = series[series.index >= now - pd.Timedelta(days=14)]
    train_hours = series[series.index < now - pd.Timedelta(days=42)]
    traffic_psi = psi(train_hours, recent_hours)
    drift.append({"feature": "hourly_trucks", "psi": round(traffic_psi, 4), "alert": traffic_psi > PSI_ALERT})

    history = series[series.index >= now - pd.Timedelta(days=7)]
    tiers = pd.Series([q["tier"] for q in queue]).value_counts()
    next24 = forecast[forecast["h"] <= 24]

    snapshot = {
        "meta": {
            "post": settings.post,
            "now": now.isoformat(),
            "sla_hours": settings.sla_hours,
            "data": "synthetic",
            "declarations": int(len(decl)),
            "split": {s: int((df["split"] == s).sum()) for s in ("train", "val", "test")},
            "build_seconds": None,
        },
        "summary": {
            "open_declarations": len(queue),
            "high_risk": int(tiers.get("high", 0)),
            "medium_risk": int(tiers.get("medium", 0)),
            "low_risk": int(tiers.get("low", 0)),
            "median_expected_hours": float(np.median([q["expected_hours"] for q in queue])) if queue else 0.0,
            "at_risk_of_sla_breach": int(sum(q["p_within_sla"] < 0.5 for q in queue)),
            "trucks_next_24h": int(round(next24["forecast"].sum())),
            "peak_hour_next_24h": next24["forecast"].idxmax().isoformat(),
            "peak_trucks_next_24h": float(next24["forecast"].max()),
            "trucks_last_24h": int(series.iloc[-24:].sum()),
        },
        "queue": queue,
        "details": details,
        "traffic": {
            "history": [{"t": t.isoformat(), "trucks": int(v)} for t, v in history.items()],
            "forecast": [
                {"t": t.isoformat(), **{k: (v if isinstance(v, str) else float(v)) for k, v in r.items()}}
                for t, r in forecast.iterrows()
            ],
            "tier": traffic_backtest["tier"],
            "model_labels": {"seasonal_naive": "Seasonal naive", "holt_winters": "Holt-Winters", "lightgbm": "LightGBM"},
            "holidays": [
                {"date": d.date().isoformat(), "name": n, "countries": c}
                for d, n, c in world.holidays.itertuples(index=False)
                if now - pd.Timedelta(days=7) <= d <= now + pd.Timedelta(days=4)
            ],
            "trucks_per_lane_per_hour": settings.trucks_per_lane_per_hour,
        },
        "models": {
            "clearance": clearance_metrics,
            "anomaly": anomaly_metrics | {
                "weights": WEIGHTS,
                "thresholds": {"high": anomaly.high_threshold, "medium": anomaly.medium_threshold},
            },
            "traffic": traffic_backtest,
        },
        "rings": anomaly.rings(),
        "fairness": anomaly.fairness(test),
        "quality": quality,
        "drift": drift,
    }
    snapshot["meta"]["build_seconds"] = round(time.perf_counter() - t0, 1)
    return snapshot


def write_snapshot(snapshot: dict) -> None:
    ARTIFACTS_DIR.mkdir(exist_ok=True)
    path = ARTIFACTS_DIR / "snapshot.json"
    # Write-then-rename so an interrupted build never leaves a half-written snapshot behind.
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(snapshot, default=_json_default), encoding="utf-8")
    os.replace(tmp, path)


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, pd.Timestamp):
        return o.isoformat()
    raise TypeError(type(o))


if __name__ == "__main__":
    snap = build_snapshot()
    write_snapshot(snap)
    m = snap["models"]
    print(json.dumps(
        {"summary": snap["summary"], "clearance": m["clearance"], "anomaly": m["anomaly"],
         "traffic_tier": m["traffic"]["tier"], "rings": snap["rings"], "drift": snap["drift"],
         "build_seconds": snap["meta"]["build_seconds"]},
        indent=2, default=_json_default,
    ))
