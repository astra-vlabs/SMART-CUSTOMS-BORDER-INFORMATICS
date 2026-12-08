"""Pillar 2 — revenue anomaly detection.

A hybrid of three complementary signals, never one alone:
* outlier  — Isolation Forest on value/weight deviations within HS code (unseen patterns)
* benchmark — declared unit value vs external price benchmark and the HS code's 30-day
             history, plus declared weight vs the weighbridge reading (quantity fraud)
* network  — agent / supplier / importer graph; nodes tied to unusually many suspicious
             declarations (collusion rings) raise the score of everything they touch

The risk score is a fixed weighted sum of the three, so its breakdown is exact and explainable.
"""

import networkx as nx
import numpy as np
import pandas as pd
import shap
from sklearn.ensemble import IsolationForest
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score

from customs.config import SETTINGS

OUTLIER_FEATURES = {
    "log_price_ratio": "Unit value vs commodity benchmark",
    "log_hist_ratio": "Unit value vs 30-day HS average",
    "weight_discrepancy": "Weighbridge vs declared weight",
    "doc_completeness": "Document completeness",
}
WEIGHTS = {"outlier": 0.40, "benchmark": 0.35, "network": 0.25}
COMPONENT_LABELS = {
    "outlier": "Statistical outlier",
    "benchmark": "Benchmark checks",
    "network": "Network links",
}


def add_history_ratio(df: pd.DataFrame) -> pd.DataFrame:
    """Log ratio of unit value to the HS code's trailing 30-day median (past declarations only)."""
    df = df.sort_values("submitted_at").copy()
    trailing = df.groupby("hs_code", group_keys=False)[["submitted_at", "log_value_per_kg"]].apply(
        lambda g: g.set_index("submitted_at")["log_value_per_kg"]
        .rolling("30D", closed="left").median().set_axis(g.index)
    )
    df["hist_log_value_per_kg"] = trailing.reindex(df.index)
    df["hist_log_value_per_kg"] = df["hist_log_value_per_kg"].fillna(np.log(df["benchmark_usd_per_kg"]))
    df["log_hist_ratio"] = df["log_value_per_kg"] - df["hist_log_value_per_kg"]
    return df


def price_score(df: pd.DataFrame) -> pd.Series:
    r = 0.5 * df["log_price_ratio"] + 0.5 * df["log_hist_ratio"]
    under = np.clip(-r / 0.9, 0, 1)  # ~60% below benchmark saturates
    over = 0.8 * np.clip((r - 0.4) / 0.9, 0, 1)  # far above the declared HS code suggests misclassification
    return pd.Series(np.maximum(under, over), index=df.index)


def weight_score(df: pd.DataFrame) -> pd.Series:
    """Weighbridge heavier than declared -> under-declared quantity. ~30% over saturates."""
    return np.clip((df["weight_discrepancy"] - 0.05) / 0.25, 0, 1)


def benchmark_score(df: pd.DataFrame) -> pd.Series:
    return np.maximum(price_score(df), weight_score(df))


class AnomalyModel:
    def __init__(self, seed: int = SETTINGS.seed):
        self.seed = seed

    def fit(self, train: pd.DataFrame) -> "AnomalyModel":
        x = train[list(OUTLIER_FEATURES)]
        self.iforest = IsolationForest(n_estimators=300, random_state=self.seed).fit(x)
        self.train_outlier_raw = np.sort(-self.iforest.score_samples(x))
        self.explainer = shap.TreeExplainer(self.iforest)

        self._fit_graph(train)
        self.train_network_raw = np.sort(self._network_raw(train))

        comps = self._components(train)
        risk = sum(WEIGHTS[k] * comps[k] for k in WEIGHTS)
        self.high_threshold = float(risk.quantile(1 - SETTINGS.high_risk_share))
        self.medium_threshold = float(risk.quantile(1 - SETTINGS.high_risk_share - SETTINGS.medium_risk_share))
        return self

    # --- network pillar -------------------------------------------------------------
    def _fit_graph(self, train: pd.DataFrame) -> None:
        suspicious = (price_score(train) > 0.5) | (train["weight_discrepancy"].abs() > 0.15)
        self.base_rate = float(suspicious.mean())
        a = 20  # Bayesian smoothing: small nodes shrink toward the base rate
        prior = {}
        for col in ("agent_id", "supplier_id", "importer_id"):
            g = suspicious.groupby(train[col]).agg(["sum", "count"])
            prior.update(((g["sum"] + a * self.base_rate) / (g["count"] + a)).to_dict())

        graph = nx.Graph()
        for u, v in (("agent_id", "supplier_id"), ("agent_id", "importer_id"), ("supplier_id", "importer_id")):
            for (n1, n2), w in train.groupby([u, v]).size().items():
                if graph.has_edge(n1, n2):
                    graph[n1][n2]["weight"] += w
                else:
                    graph.add_edge(n1, n2, weight=int(w))
        nx.set_node_attributes(graph, prior, "prior")

        lift = {}
        for node in graph.nodes:
            nbrs = graph[node]
            total = sum(d["weight"] for d in nbrs.values())
            neighbour = sum(d["weight"] * prior[n] for n, d in nbrs.items()) / total if total else self.base_rate
            lift[node] = (0.6 * prior[node] + 0.4 * neighbour) / self.base_rate
        nx.set_node_attributes(graph, lift, "lift")
        self.graph = graph
        self.lift = lift

    def _network_raw(self, df: pd.DataFrame) -> np.ndarray:
        agent = df["agent_id"].map(self.lift).fillna(1.0)
        supplier = df["supplier_id"].map(self.lift).fillna(1.0)
        return np.maximum(agent, supplier).to_numpy()

    def rings(self, min_lift: float = 2.0) -> list[dict]:
        """Connected groups of high-lift agents and suppliers — candidate collusion rings."""
        hot = [n for n, d in self.graph.nodes(data=True) if d["lift"] >= min_lift and not n.startswith("IM")]
        sub = self.graph.subgraph(hot)
        rings = []
        for comp in nx.connected_components(sub):
            if len(comp) < 2:
                continue
            members = sorted(comp, key=lambda n: -self.lift[n])
            rings.append({
                "members": [{"id": n, "role": "agent" if n.startswith("AG") else "supplier",
                             "lift": round(self.lift[n], 2)} for n in members],
                "shared_declarations": int(sum(d["weight"] for _, _, d in sub.subgraph(comp).edges(data=True))),
            })
        return sorted(rings, key=lambda r: -len(r["members"]))

    # --- scoring --------------------------------------------------------------------
    def _components(self, df: pd.DataFrame) -> pd.DataFrame:
        outlier_raw = -self.iforest.score_samples(df[list(OUTLIER_FEATURES)])
        return pd.DataFrame(
            {
                "outlier": np.searchsorted(self.train_outlier_raw, outlier_raw) / len(self.train_outlier_raw),
                "benchmark": benchmark_score(df).to_numpy(),
                "network": np.searchsorted(self.train_network_raw, self._network_raw(df)) / len(self.train_network_raw),
            },
            index=df.index,
        )

    def score(self, df: pd.DataFrame) -> pd.DataFrame:
        comps = self._components(df)
        comps["risk"] = sum(WEIGHTS[k] * comps[k] for k in WEIGHTS)
        comps["tier"] = np.select(
            [comps["risk"] >= self.high_threshold, comps["risk"] >= self.medium_threshold], ["high", "medium"], "low"
        )
        return comps

    def explain(self, df: pd.DataFrame, scores: pd.DataFrame) -> list[dict]:
        x = df[list(OUTLIER_FEATURES)]
        # Isolation Forest SHAP is in path-length units (higher = more normal); negate so + means "more anomalous".
        sv = -self.explainer.shap_values(x)
        out = []
        for (idx, row), s in zip(df.iterrows(), sv):
            sc = scores.loc[idx]
            out.append({
                "components": [
                    {"key": k, "label": COMPONENT_LABELS[k], "score": float(sc[k]),
                     "weight": w, "contribution": float(w * sc[k])}
                    for k, w in WEIGHTS.items()
                ],
                "outlier_shap": sorted(
                    [{"feature": f, "label": OUTLIER_FEATURES[f], "value": _display(f, row[f]), "shap": float(v)}
                     for f, v in zip(OUTLIER_FEATURES, s)],
                    key=lambda d: -abs(d["shap"]),
                ),
                "reasons": self._reasons(row),
            })
        return out

    def _reasons(self, row: pd.Series) -> list[str]:
        reasons = []
        bench = np.exp(row["log_price_ratio"]) - 1
        hist = np.exp(row["log_hist_ratio"]) - 1
        if bench < -0.25:
            reasons.append(f"Declared unit value is {-bench:.0%} below the commodity benchmark for HS {row['hs_code']}")
        if hist < -0.25:
            reasons.append(f"Declared unit value is {-hist:.0%} below the 30-day average for HS {row['hs_code']}")
        if bench > 0.5:
            reasons.append(
                f"Unit value is {bench + 1:.1f}x the benchmark for declared HS {row['hs_code']}"
                " — goods may be misclassified"
            )
        if row["weight_discrepancy"] > 0.08:
            reasons.append(f"Weighbridge weight is {row['weight_discrepancy']:.0%} above the declared weight")
        for col, role in (("agent_id", "Clearing agent"), ("supplier_id", "Supplier")):
            lift = self.lift.get(row[col], 1.0)
            if lift >= 2.0:
                reasons.append(f"{role} {row[col]} is linked to {lift:.1f}x the usual rate of suspicious declarations")
        if row["doc_completeness"] < 0.7:
            reasons.append(f"Supporting documents are only {row['doc_completeness']:.0%} complete")
        return reasons

    # --- evaluation & governance ----------------------------------------------------
    def evaluate(self, test: pd.DataFrame) -> dict:
        s = self.score(test)
        y = test["is_fraud"].astype(int)
        high = (s["tier"] == "high").astype(int)
        flagged = (s["tier"] != "low").astype(int)
        top = s["risk"] >= s["risk"].quantile(0.95)
        return {
            "n": int(len(test)),
            "fraud_rate": float(y.mean()),
            "auc_roc": {"hybrid": float(roc_auc_score(y, s["risk"]))}
            | {k: float(roc_auc_score(y, s[k])) for k in WEIGHTS},
            "high_tier": {
                "precision": float(precision_score(y, high, zero_division=0)),
                "recall": float(recall_score(y, high)),
                "f1": float(f1_score(y, high)),
                "flag_rate": float(high.mean()),
            },
            "high_or_medium": {
                "precision": float(precision_score(y, flagged, zero_division=0)),
                "recall": float(recall_score(y, flagged)),
                "f1": float(f1_score(y, flagged)),
                "flag_rate": float(flagged.mean()),
            },
            "precision_at_top5pct": float(y[top].mean()),
            "recall_by_fraud_type": {
                t: float(high[test["fraud_type"] == t].mean())
                for t in ("undervaluation", "misclassification", "quantity")
            },
        }

    def fairness(self, df: pd.DataFrame) -> list[dict]:
        """High-tier flag rate vs observed fraud rate by origin — gaps are for human review."""
        s = self.score(df)
        g = pd.DataFrame({"origin": df["origin_country"], "flag": s["tier"] == "high", "fraud": df["is_fraud"]})
        agg = g.groupby("origin").agg(n=("flag", "size"), flag_rate=("flag", "mean"), fraud_rate=("fraud", "mean"))
        agg = agg.sort_values("n", ascending=False).reset_index()
        return agg.to_dict(orient="records")


def _display(feature: str, value: float) -> str:
    if feature in ("log_price_ratio", "log_hist_ratio"):
        return f"{np.exp(value) - 1:+.0%}"
    if feature == "weight_discrepancy":
        return f"{value:+.1%}"
    return f"{value:.0%}"
