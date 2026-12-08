"""Representative synthetic data for Beitbridge.

Stands in for the ingestion layer until ZIMRA data access exists. It produces the
three source categories from the blueprint:

* transactional — ASYCUDA-style declarations (with ground-truth fraud labels for evaluation)
* operational/IoT — hourly truck arrivals (weighbridge/RFID/ANPR counts), weighbridge weights
* external reference — daily commodity unit-price benchmarks and SA/ZW public holidays

The generating process deliberately couples the pillars: congestion drives queue length,
queue length drives clearance time, and fraud drives both inspection and clearance delays.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from customs.config import SETTINGS, Settings

# code, description, benchmark USD per kg, clearance complexity (1-5), typical consignment kg (lo, hi)
HS_CATALOGUE = [
    ("1005", "Maize", 0.32, 1, (20_000, 34_000)),
    ("1701", "Cane sugar", 0.55, 1, (20_000, 34_000)),
    ("2710", "Petroleum oils", 0.95, 3, (25_000, 38_000)),
    ("3102", "Nitrogen fertilisers", 0.48, 2, (20_000, 34_000)),
    ("2523", "Portland cement", 0.12, 1, (25_000, 34_000)),
    ("7208", "Flat-rolled steel", 0.85, 2, (18_000, 32_000)),
    ("0808", "Apples and pears", 1.10, 2, (12_000, 24_000)),
    ("2203", "Beer", 1.30, 3, (15_000, 26_000)),
    ("1507", "Soya-bean oil", 1.25, 2, (18_000, 30_000)),
    ("3923", "Plastic packaging", 2.10, 2, (4_000, 12_000)),
    ("4011", "Pneumatic tyres", 3.40, 3, (6_000, 14_000)),
    ("8544", "Insulated cables", 6.50, 3, (5_000, 15_000)),
    ("3004", "Medicaments", 38.0, 4, (1_500, 6_000)),
    ("8703", "Motor vehicles", 11.0, 4, (8_000, 20_000)),
    ("8429", "Earth-moving machinery", 14.0, 4, (12_000, 30_000)),
    ("8471", "Computers", 55.0, 5, (800, 3_500)),
    ("8517", "Mobile phones", 160.0, 5, (300, 1_500)),
    ("6109", "Cotton T-shirts", 9.0, 3, (2_000, 8_000)),
]

ORIGINS = ["ZA", "CN", "IN", "AE", "BW", "DE", "JP", "ZM"]
ORIGIN_WEIGHTS = [0.68, 0.11, 0.06, 0.04, 0.04, 0.03, 0.02, 0.02]

# Fixed-date public holidays inside the synthetic window plus the forecast horizon.
HOLIDAYS = pd.DataFrame(
    [
        ("2026-04-03", "Good Friday", "ZA,ZW"),
        ("2026-04-06", "Easter Monday / Family Day", "ZA,ZW"),
        ("2026-04-18", "Independence Day", "ZW"),
        ("2026-04-27", "Freedom Day", "ZA"),
        ("2026-05-01", "Workers' Day", "ZA,ZW"),
        ("2026-05-25", "Africa Day", "ZW"),
        ("2026-06-16", "Youth Day", "ZA"),
        ("2026-08-10", "Heroes' Day / Women's Day observed", "ZA,ZW"),
        ("2026-08-11", "Defence Forces Day", "ZW"),
        ("2026-09-24", "Heritage Day", "ZA"),
        ("2026-12-16", "Day of Reconciliation", "ZA"),
        ("2026-12-22", "Unity Day", "ZW"),
        ("2026-12-25", "Christmas Day", "ZA,ZW"),
        ("2026-12-26", "Boxing Day / Day of Goodwill", "ZA,ZW"),
    ],
    columns=["date", "name", "countries"],
).assign(date=lambda d: pd.to_datetime(d["date"]))

# Hour-of-day arrival shape at the border (morning and late-afternoon peaks).
HOURLY_PROFILE = np.array(
    [0.35, 0.3, 0.3, 0.35, 0.5, 0.8, 1.2, 1.5, 1.6, 1.5, 1.35, 1.25,
     1.2, 1.2, 1.3, 1.45, 1.5, 1.35, 1.1, 0.9, 0.75, 0.6, 0.5, 0.4]
)
WEEKDAY_FACTOR = np.array([1.05, 1.0, 1.0, 1.05, 1.15, 0.85, 0.65])  # Mon..Sun


@dataclass
class World:
    declarations: pd.DataFrame
    arrivals: pd.DataFrame  # hourly truck arrivals, index = hour timestamp
    benchmarks: pd.DataFrame  # daily USD/kg benchmark per HS code
    hs: pd.DataFrame
    holidays: pd.DataFrame


def calendar_multiplier(ts: pd.DatetimeIndex) -> np.ndarray:
    """Demand multiplier for month-end surges, pre-holiday rushes and holiday lulls."""
    day = ts.normalize()
    holiday_days = set(HOLIDAYS["date"])
    is_holiday = np.array([d in holiday_days for d in day])
    is_pre_holiday = np.array([(d + pd.Timedelta(days=1)) in holiday_days for d in day])
    month_end = (ts.days_in_month - ts.day) < 3
    mult = np.ones(len(ts))
    mult *= np.where(month_end, 1.25, 1.0)
    mult *= np.where(is_pre_holiday, 1.3, 1.0)
    mult *= np.where(is_holiday, 0.65, 1.0)
    return mult


def arrival_intensity(ts: pd.DatetimeIndex, base: float = 24.0) -> np.ndarray:
    """Expected trucks per hour, before noise. Also used as ground truth for the forecast horizon."""
    trend = 1 + 0.0004 * ((ts - ts[0]) / pd.Timedelta(days=1)).to_numpy()
    return base * HOURLY_PROFILE[ts.hour] * WEEKDAY_FACTOR[ts.dayofweek] * calendar_multiplier(ts) * trend


def generate(settings: Settings = SETTINGS) -> World:
    rng = np.random.default_rng(settings.seed)
    start = (settings.now - pd.Timedelta(days=settings.history_days)).floor("D")

    hs = pd.DataFrame(HS_CATALOGUE, columns=["hs_code", "description", "base_usd_per_kg", "complexity", "kg_range"])

    # --- External reference: daily benchmarks with per-commodity drift and seasonality.
    days = pd.date_range(start, settings.now.floor("D") + pd.Timedelta(days=3), freq="D")
    t = np.arange(len(days)) / 365
    bench_rows = []
    for _, row in hs.iterrows():
        drift = rng.normal(0.04, 0.06)
        season = rng.uniform(0, 0.05)
        price = row.base_usd_per_kg * (1 + drift * t) * (1 + season * np.sin(2 * np.pi * t + rng.uniform(0, 6)))
        bench_rows.append(pd.DataFrame({"date": days, "hs_code": row.hs_code, "benchmark_usd_per_kg": price}))
    benchmarks = pd.concat(bench_rows, ignore_index=True)

    # --- IoT: hourly truck arrivals (gamma-Poisson for overdispersion).
    hours = pd.date_range(start, settings.now.floor("h") - pd.Timedelta(hours=1), freq="h")
    lam = arrival_intensity(hours) * rng.gamma(20, 1 / 20, len(hours))
    arrivals = pd.DataFrame({"trucks": rng.poisson(lam)}, index=hours)
    arrivals.index.name = "hour"

    # --- Entities. A small collusion ring of agents and suppliers carries most of the fraud.
    n_agents, n_importers, n_suppliers = 60, 500, 200
    agents = [f"AG{i:03d}" for i in range(n_agents)]
    importers = [f"IM{i:04d}" for i in range(n_importers)]
    suppliers = [f"SU{i:03d}" for i in range(n_suppliers)]
    ring_agents = set(rng.choice(agents, 3, replace=False))
    ring_suppliers = set(rng.choice(suppliers, 6, replace=False))
    importer_compliance = dict(zip(importers, rng.beta(8, 2, n_importers)))

    # --- Transactional: declarations submitted in proportion to arrival intensity.
    n = settings.n_declarations
    weights = arrival_intensity(hours)
    sub_hour = rng.choice(len(hours), n, p=weights / weights.sum())
    submitted = hours[sub_hour] + pd.to_timedelta(rng.uniform(0, 3600, n), unit="s")
    order = np.argsort(submitted.to_numpy())
    submitted = submitted[order].floor("s")
    sub_hour = sub_hour[order]

    hs_idx = rng.choice(len(hs), n, p=np.full(len(hs), 1 / len(hs)))
    agent = rng.choice(agents, n)
    importer = rng.choice(importers, n)
    # Ring agents route disproportionately through ring suppliers.
    supplier = rng.choice(suppliers, n)
    in_ring_agent = np.isin(agent, list(ring_agents))
    ring_pick = rng.random(n) < 0.55
    supplier = np.where(in_ring_agent & ring_pick, rng.choice(sorted(ring_suppliers), n), supplier)
    in_ring = in_ring_agent | np.isin(supplier, list(ring_suppliers))
    origin = rng.choice(ORIGINS, n, p=ORIGIN_WEIGHTS)

    true_hs = hs.iloc[hs_idx].reset_index(drop=True)
    lo = true_hs["kg_range"].str[0].to_numpy()
    hi = true_hs["kg_range"].str[1].to_numpy()
    true_weight = rng.uniform(lo, hi)

    bench_lookup = benchmarks.set_index(["date", "hs_code"])["benchmark_usd_per_kg"]
    sub_day = submitted.normalize()
    true_bench = bench_lookup.reindex(list(zip(sub_day, true_hs["hs_code"]))).to_numpy()
    true_value = true_weight * true_bench * rng.lognormal(0, 0.18, n)

    fraud_rate = np.where(in_ring, 0.32, 0.025)
    is_fraud = rng.random(n) < fraud_rate
    fraud_type = np.where(
        is_fraud, rng.choice(["undervaluation", "misclassification", "quantity"], n, p=[0.6, 0.2, 0.2]), "none"
    )

    declared_hs = true_hs["hs_code"].to_numpy().copy()
    declared_value = true_value.copy()
    declared_weight = true_weight.copy()

    under = fraud_type == "undervaluation"
    declared_value[under] *= rng.uniform(0.3, 0.65, under.sum())

    # Misclassification: declared under a cheaper HS code; value stays true, so unit value looks high.
    mis = np.flatnonzero(fraud_type == "misclassification")
    base_price = dict(zip(hs.hs_code, hs.base_usd_per_kg))
    codes = hs.hs_code.to_numpy()
    for i in mis:
        cheaper = [c for c in codes if base_price[c] < base_price[declared_hs[i]] * 0.5]
        if cheaper:
            declared_hs[i] = rng.choice(cheaper)
            declared_value[i] *= rng.uniform(0.75, 0.95)  # usually trimmed a little too
        else:
            fraud_type[i] = "undervaluation"
            declared_value[i] *= rng.uniform(0.3, 0.65)

    qty = fraud_type == "quantity"
    shrink = rng.uniform(0.55, 0.8, qty.sum())
    declared_weight[qty] *= shrink
    declared_value[qty] *= shrink

    weighbridge_weight = true_weight * rng.normal(1.0, 0.015, n)

    # --- Operational context at submission.
    trucks = arrivals["trucks"].to_numpy()
    recent_load = pd.Series(trucks).rolling(6, min_periods=1).sum().to_numpy()
    queue_length = np.maximum(0, recent_load[sub_hour] * 0.45 + rng.normal(0, 6, n)).round()

    compliance = np.array([importer_compliance[i] for i in importer])
    doc_completeness = np.clip(rng.beta(9, 1.5, n) - np.where(is_fraud, 0.08, 0), 0.2, 1.0)
    complexity = hs.set_index("hs_code").loc[declared_hs, "complexity"].to_numpy()
    inspect_p = 0.10 + 0.30 * (compliance < 0.65) + 0.25 * is_fraud + 0.05 * (complexity >= 4)
    inspection = rng.random(n) < inspect_p

    hour = submitted.hour.to_numpy()
    weekend = submitted.dayofweek.to_numpy() >= 5
    night = (hour < 6) | (hour >= 20)
    log_h = (
        1.15
        + 0.22 * complexity
        + 1.05 * inspection
        + 1.6 * (1 - doc_completeness)
        + 0.011 * queue_length
        + 1.0 * (1 - compliance)
        + 0.30 * weekend
        + 0.25 * night
        + 0.25 * is_fraud
        + rng.normal(0, 0.33, n)
    )
    clearance_hours = np.exp(log_h)

    cleared_at = submitted + pd.to_timedelta(clearance_hours, unit="h")
    cleared = np.asarray(cleared_at <= settings.now)
    observed_hours = np.where(cleared, clearance_hours, (settings.now - submitted) / pd.Timedelta(hours=1))

    declarations = pd.DataFrame(
        {
            "decl_id": [f"BB26-{i:06d}" for i in range(1, n + 1)],
            "submitted_at": submitted,
            "hs_code": declared_hs,
            "origin_country": origin,
            "importer_id": importer,
            "agent_id": agent,
            "supplier_id": supplier,
            "declared_value_usd": declared_value.round(2),
            "declared_weight_kg": declared_weight.round(1),
            "weighbridge_weight_kg": weighbridge_weight.round(1),
            "doc_completeness": doc_completeness.round(3),
            "importer_compliance": compliance.round(3),
            "inspection_flag": inspection,
            "queue_length": queue_length.astype(int),
            "clearance_hours": observed_hours.round(3),
            "cleared": cleared,
            # Ground truth — only available because the data is synthetic. Used for evaluation, never as features.
            "is_fraud": is_fraud,
            "fraud_type": fraud_type,
            "true_hs_code": true_hs["hs_code"].to_numpy(),
        }
    )
    hs = hs.drop(columns="kg_range")
    return World(declarations, arrivals, benchmarks, hs, HOLIDAYS)
