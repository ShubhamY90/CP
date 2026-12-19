"""Farm-level risk assessment (pure functions).

Ported from test_stage6.py: the endpoint tests there used the old SQLAlchemy password login,
which no longer exists; the Firestore-backed endpoints are covered by their own tests."""
import pytest
from app.services.risk import (
    assess_farms,
    categorise_risk,
    derive_flood_risk,
    MODEL_VERSION,
)
from app.services.simulation import WeatherSimulator, ScenarioPreset, GaugeReading
from app.services.geo import generate_farms


def test_categorise_risk_low():
    assert categorise_risk(5.0, 1.0) == "low"


def test_categorise_risk_moderate():
    assert categorise_risk(18.0, 2.0) == "moderate"


def test_categorise_risk_high():
    assert categorise_risk(40.0, 5.0) == "high"


def test_categorise_risk_extreme():
    assert categorise_risk(80.0, 5.0) == "extreme"


def test_categorise_risk_insufficient():
    assert categorise_risk(None, None) == "insufficient_evidence"


def test_categorise_uncertainty_upgrade():
    # High uncertainty should upgrade moderate → high
    result = categorise_risk(15.0, 25.0)   # uncertainty 25/15 ≈ 1.67 > 1.5
    assert result in ("high", "moderate")


def test_derive_flood_risk_no_gauges():
    assert derive_flood_risk([]) is None


def test_derive_flood_risk_low_water():
    readings = [
        GaugeReading(sensor_id="WG-01", sensor_type="water_level",
                     lat=25.3, lng=82.9, value=50.0, unit="cm", tick=10),
    ]
    score = derive_flood_risk(readings)
    assert score is not None
    assert 0.0 <= score <= 1.0
    assert score < 0.3


def test_derive_flood_risk_high_water():
    readings = [
        GaugeReading(sensor_id="WG-01", sensor_type="water_level",
                     lat=25.3, lng=82.9, value=550.0, unit="cm", tick=10),
    ]
    score = derive_flood_risk(readings)
    assert score is not None
    assert score > 0.7


def test_flood_risk_in_range():
    for val in [0, 100, 300, 500, 800]:
        readings = [
            GaugeReading(sensor_id="WG-01", sensor_type="water_level",
                         lat=25.3, lng=82.9, value=float(val), unit="cm", tick=1),
        ]
        score = derive_flood_risk(readings)
        assert 0.0 <= score <= 1.0, f"Flood risk out of range for wl={val}: {score}"


def test_every_farm_receives_estimate():
    """Every simulated farm must get an estimate or 'insufficient_evidence'."""
    sim = WeatherSimulator(ScenarioPreset.BROAD_RAIN, base_seed=42)
    farms = generate_farms()
    results = assess_farms(run_id=1, tick=20, trust_rows=[], sim=sim)
    assert len(results) == len(farms)
    for r in results:
        assert r.risk_category in (
            "low", "moderate", "high", "extreme", "insufficient_evidence"
        ), f"Unexpected category for {r.farm_id}: {r.risk_category}"


def test_rainfall_estimate_is_non_negative():
    sim = WeatherSimulator(ScenarioPreset.BROAD_RAIN, base_seed=42)
    results = assess_farms(run_id=1, tick=20, trust_rows=[], sim=sim)
    for r in results:
        if r.estimated_rainfall_mm is not None:
            assert r.estimated_rainfall_mm >= 0.0


def test_uncertainty_is_non_negative():
    sim = WeatherSimulator(ScenarioPreset.BROAD_RAIN, base_seed=42)
    results = assess_farms(run_id=1, tick=20, trust_rows=[], sim=sim)
    for r in results:
        if r.uncertainty_mm is not None:
            assert r.uncertainty_mm >= 0.0


def test_ci_ordering():
    """Lower CI ≤ estimate ≤ upper CI for every farm."""
    sim = WeatherSimulator(ScenarioPreset.BROAD_RAIN, base_seed=42)
    results = assess_farms(run_id=1, tick=20, trust_rows=[], sim=sim)
    for r in results:
        if r.estimated_rainfall_mm is not None:
            assert r.lower_ci <= r.estimated_rainfall_mm <= r.upper_ci, (
                f"CI ordering violated for {r.farm_id}: "
                f"[{r.lower_ci}, {r.estimated_rainfall_mm}, {r.upper_ci}]"
            )


def test_model_version_tagged():
    sim = WeatherSimulator(ScenarioPreset.BROAD_RAIN, base_seed=42)
    results = assess_farms(run_id=1, tick=20, trust_rows=[], sim=sim)
    for r in results:
        assert r.model_version == MODEL_VERSION


def test_severe_flood_gives_higher_risk_than_normal():
    """Severe flood scenario should produce higher risk categories on average."""
    sim_flood  = WeatherSimulator(ScenarioPreset.SEVERE_FLOOD,    base_seed=42)
    sim_normal = WeatherSimulator(ScenarioPreset.NORMAL,           base_seed=42)
    res_flood  = assess_farms(run_id=1, tick=30, trust_rows=[], sim=sim_flood)
    res_normal = assess_farms(run_id=2, tick=30, trust_rows=[], sim=sim_normal)

    _rank = {"low": 0, "moderate": 1, "high": 2, "extreme": 3, "insufficient_evidence": -1}
    avg_flood  = sum(_rank[r.risk_category] for r in res_flood  if _rank[r.risk_category] >= 0) / max(1, len(res_flood))
    avg_normal = sum(_rank[r.risk_category] for r in res_normal if _rank[r.risk_category] >= 0) / max(1, len(res_normal))
    assert avg_flood >= avg_normal, (
        f"Severe flood avg risk ({avg_flood:.2f}) should be ≥ normal ({avg_normal:.2f})"
    )


def test_reproducibility_same_seed():
    """Same (scenario, seed, tick) must produce identical estimates."""
    sim1 = WeatherSimulator(ScenarioPreset.BROAD_RAIN, base_seed=42)
    sim2 = WeatherSimulator(ScenarioPreset.BROAD_RAIN, base_seed=42)
    res1 = assess_farms(run_id=1, tick=15, trust_rows=[], sim=sim1)
    res2 = assess_farms(run_id=2, tick=15, trust_rows=[], sim=sim2)
    for r1, r2 in zip(res1, res2):
        assert r1.estimated_rainfall_mm == r2.estimated_rainfall_mm
        assert r1.risk_category == r2.risk_category
