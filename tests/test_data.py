import pandas as pd

from customs.data.synthetic import generate
from customs.features import chronological_split, psi
from customs.quality import run_checks


def test_generation_is_deterministic(world, settings):
    again = generate(settings)
    pd.testing.assert_frame_equal(world.declarations, again.declarations)


def test_censoring_only_affects_recent_declarations(world, settings):
    d = world.declarations
    open_ = d[~d["cleared"]]
    assert len(open_) > 0
    # An open declaration's observed duration is exactly its time since submission.
    elapsed = (settings.now - open_["submitted_at"]).dt.total_seconds() / 3600
    assert (abs(open_["clearance_hours"] - elapsed) < 0.01).all()


def test_split_is_chronological(frames):
    assert frames["train"]["submitted_at"].max() <= frames["val"]["submitted_at"].min()
    assert frames["val"]["submitted_at"].max() <= frames["test"]["submitted_at"].min()


def test_split_fractions():
    times = pd.Series(pd.date_range("2026-01-01", periods=100, freq="h"))
    counts = chronological_split(times, (0.7, 0.15, 0.15)).value_counts()
    assert counts["train"] == 70 and counts["test"] == 15


def test_psi_detects_shift():
    import numpy as np

    rng = np.random.default_rng(0)
    base = rng.normal(0, 1, 5000)
    assert psi(base, rng.normal(0, 1, 5000)) < 0.05
    assert psi(base, rng.normal(1.5, 1, 5000)) > 0.2


def test_quality_checks_pass_on_clean_data(world, settings):
    checks = run_checks(world.declarations, world.arrivals, settings.now)
    assert {c["dimension"] for c in checks} == {"completeness", "consistency", "accuracy", "timeliness"}
    assert all(c["status"] == "pass" for c in checks)


def test_quality_flags_stale_iot_feed(world, settings):
    stale = world.arrivals.iloc[:-6]
    timeliness = next(c for c in run_checks(world.declarations, stale, settings.now) if c["dimension"] == "timeliness")
    assert timeliness["stale_feed"] and timeliness["status"] == "fail"
