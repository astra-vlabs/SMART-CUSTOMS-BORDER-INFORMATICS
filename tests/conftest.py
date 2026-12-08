import pytest

from customs.config import Settings
from customs.data.synthetic import generate
from customs.features import chronological_split, declaration_features
from customs.pillars.anomaly import add_history_ratio

# Small world so the suite runs in seconds; still long enough for weekly lags + backtest.
SMALL = Settings(n_declarations=5000, history_days=75)


@pytest.fixture(scope="session")
def settings():
    return SMALL


@pytest.fixture(scope="session")
def world(settings):
    return generate(settings)


@pytest.fixture(scope="session")
def frames(world, settings):
    df = add_history_ratio(declaration_features(world.declarations, world.benchmarks, world.hs))
    df["split"] = chronological_split(df["submitted_at"], settings.split)
    return {s: df[df["split"] == s] for s in ("train", "val", "test")} | {"all": df}


@pytest.fixture(scope="session")
def snapshot(settings):
    from customs.pipeline import build_snapshot

    return build_snapshot(settings, log=lambda *_: None)
