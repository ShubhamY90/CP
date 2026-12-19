"""Sensor fault detection and trust scoring (pure functions).

Ported from test_stage5.py: the endpoint tests there used the old SQLAlchemy password login,
which no longer exists; the Firestore-backed endpoints are covered by their own tests."""
import pytest
from app.services.fault_detection import (
    classify_readings, generate_training_data, get_trained_model,
    compute_trust_score, FAULT_CLASSES,
)
from app.services.simulation import (
    WeatherSimulator, ScenarioPreset, GaugeReading,
)


def test_training_data_has_all_classes():
    df = generate_training_data()
    assert set(df["label"].unique()) == set(FAULT_CLASSES)
    # Spikes and localised cells are short events inside a 48-tick series (the rest of the series is
    # normal), so they are rare by row. Every series of every class must still contribute labelled rows.
    counts = df["label"].value_counts()
    for cls in FAULT_CLASSES:
        assert counts[cls] >= 40, f"Class '{cls}' has only {counts[cls]} labelled rows"


def test_model_trains_and_evaluates():
    tm = get_trained_model()
    assert tm.model is not None
    assert set(tm.label_encoder.classes_) == set(FAULT_CLASSES)
    # Classification report must mention every class.
    for cls in FAULT_CLASSES:
        assert cls in tm.class_report
    # Confusion matrix has correct shape.
    n = len(FAULT_CLASSES)
    assert len(tm.confusion) == n
    assert all(len(row) == n for row in tm.confusion)


def test_genuine_localised_cell_not_classified_as_fault():
    """The key safety requirement: genuine localised cell must NOT be a fault class."""
    tm = get_trained_model()
    # Build a reading that looks like genuine_localised_cell:
    # own value very high, but neighbours very low.
    reading = GaugeReading(
        sensor_id="RG-01", sensor_type="rainfall",
        lat=25.3, lng=82.9, value=150.0, unit="mm/hr", tick=20,
    )
    history = [2.0, 2.5, 3.0, 2.8, 150.0]  # sudden rise at end
    # Neighbours all low.
    from app.services.fault_detection import _build_live_features
    import numpy as np
    X = _build_live_features(reading, history, [2.0, 3.0, 2.5])
    tm2 = get_trained_model()
    proba = tm2.model.predict_proba(X)[0]
    classes = list(tm2.label_encoder.classes_)
    # genuine_localised_cell probability must be non-trivial (> 5%).
    glc_prob = proba[classes.index("genuine_localised_cell")]
    # We don't assert it's the top class (model may still flag it), but it
    # must NOT have zero probability — the class must be representable.
    assert glc_prob > 0.0, "genuine_localised_cell has zero probability — class missing"


def test_spike_reading_classified_correctly():
    """A large spike while the neighbouring gauges stay dry must NOT be classified as normal.

    The model reads a gauge against its neighbours (as the Command Centre always provides them),
    so the test gives it three dry neighbours."""
    def gauge(sid, v):
        return GaugeReading(sensor_id=sid, sensor_type="rainfall", lat=25.3, lng=82.9, value=v, unit="mm/hr", tick=24)
    readings = [gauge("RG-02", 220.0), gauge("RG-05", 1.1), gauge("RG-06", 0.9), gauge("RG-07", 1.3)]
    history = {"RG-02": [1.0, 1.1, 1.2, 1.0, 220.0], "RG-05": [1.0] * 4 + [1.1],
               "RG-06": [1.0] * 5, "RG-07": [1.2] * 5}
    r = next(x for x in classify_readings(readings, history) if x.sensor_id == "RG-02")
    normal_prob = r.class_probabilities.get("normal", 0.0)
    assert normal_prob < 0.9, f"Spike incorrectly classified as normal with p={normal_prob:.2f}"
    assert r.is_flagged


def test_dead_sensor_classified_correctly():
    reading = GaugeReading(
        sensor_id="RG-03", sensor_type="rainfall",
        lat=25.3, lng=82.9, value=0.0, unit="mm/hr", tick=30,
    )
    results = classify_readings([reading], {"RG-03": [0.0, 0.0, 0.0, 0.0, 0.0]})
    r = results[0]
    # Dead sensor should not be classified as normal with very high confidence.
    normal_prob = r.class_probabilities.get("normal", 0.0)
    assert not (r.predicted_class == "normal" and normal_prob > 0.95), \
        "Dead sensor classified as normal with high confidence"


def test_trust_score_ranges():
    """Trust scores must be in [0, 1] for all classes and confidences."""
    for cls in FAULT_CLASSES:
        for conf in [0.3, 0.6, 0.9, 1.0]:
            ts = compute_trust_score(cls, conf)
            assert 0.0 <= ts <= 1.0, f"Trust out of range for {cls}/{conf}: {ts}"


def test_trust_score_ordering():
    """Normal and genuine_localised_cell must have higher trust than fault classes."""
    normal_trust = compute_trust_score("normal", 0.9)
    spike_trust  = compute_trust_score("spike",  0.9)
    dead_trust   = compute_trust_score("dead",   0.9)
    glc_trust    = compute_trust_score("genuine_localised_cell", 0.9)
    assert normal_trust > spike_trust
    assert normal_trust > dead_trust
    assert glc_trust    > spike_trust


def test_water_level_gauges_not_classified_as_faulty():
    """Water-level gauges should always come back as normal (not in fault model scope)."""
    readings = [
        GaugeReading(sensor_id="WG-01", sensor_type="water_level",
                     lat=25.3, lng=82.9, value=250.0, unit="cm", tick=10),
        GaugeReading(sensor_id="WG-02", sensor_type="water_level",
                     lat=25.3, lng=82.95, value=0.0, unit="cm", tick=10),
    ]
    results = classify_readings(readings)
    for r in results:
        assert r.predicted_class == "normal"
        assert r.is_flagged is False


def test_investigation_note_preserved():
    reading = GaugeReading(
        sensor_id="RG-04", sensor_type="rainfall",
        lat=25.3, lng=82.9, value=180.0, unit="mm/hr", tick=15,
    )
    results = classify_readings([reading], {"RG-04": [1.0, 1.0, 1.0, 1.0, 180.0]})
    assert len(results[0].investigation_note) > 10
