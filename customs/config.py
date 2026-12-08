"""Shared settings for every pillar. One place so the pillars stay one framework."""

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS_DIR = ROOT / "artifacts"
WEB_DIR = ROOT / "web"


@dataclass(frozen=True)
class Settings:
    post: str = "Beitbridge"
    seed: int = 42
    # "Now" for the synthetic world. Declarations still open at this instant are censored.
    now: pd.Timestamp = field(default_factory=lambda: pd.Timestamp("2026-09-28 08:00"))
    history_days: int = 180
    n_declarations: int = 24_000
    # Chronological split fractions (train / validation / test). Never random.
    split: tuple[float, float, float] = (0.70, 0.15, 0.15)
    sla_hours: float = 24.0
    forecast_horizon_hours: int = 72
    # Share of scored declarations placed in each risk tier (calibrated on the training period).
    high_risk_share: float = 0.05
    medium_risk_share: float = 0.15
    trucks_per_lane_per_hour: int = 12


SETTINGS = Settings()
