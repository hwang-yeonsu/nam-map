"""측정 오케스트레이션 + 결함 분리·무력화 테스트(합성 앰프 라이브러리)."""

import math

import numpy as np
import pytest
from scipy.signal import butter, sosfilt

from nam_map import defects as df
from nam_map import dsp, features, gate0, measure, qtech
from nam_map import stimuli as st

FS = st.FS
STIMS = st.build_stimuli()
IRS = gate0.synth_cab_responses()[:3]  # 기준 IR 3개 대역(테스트용 합성)


def _noise_floor(n: int, seed: int, db: float) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal(n) * 10 ** (db / 20)


def _post(fn, sos=None, floor_db=None, seed=0):
    def run(x: np.ndarray) -> np.ndarray:
        y = fn(x.astype(np.float64))
        if sos is not None:
            y = sosfilt(sos, y)
        if floor_db is not None:
            y = y + _noise_floor(len(y), seed, floor_db)
        return y.astype(np.float32)

    return run


LP6K = butter(2, 6000, fs=FS, output="sos")
LP8K = butter(2, 8000, fs=FS, output="sos")
HP = butter(1, 150, "high", fs=FS, output="sos")

# 무기억 비선형 + 저역통과·잡음 바닥으로 만든 앰프 10개
LIBRARY = {
    "tanh1.5": _post(lambda x: np.tanh(1.5 * x)),
    "tanh4": _post(lambda x: np.tanh(4 * x)),
    "tanh10_lp6k": _post(lambda x: np.tanh(10 * x), LP6K),
    "tanh25_floor": _post(lambda x: np.tanh(25 * x), LP8K, floor_db=-96, seed=1),
    "asym": _post(lambda x: np.tanh(6 * x + 0.2) - np.tanh(0.2), floor_db=-90, seed=2),
    "atan": _post(lambda x: 2 / np.pi * np.arctan(5 * x), LP8K),
    "cubic": _post(lambda x: (lambda c: 1.5 * (c - c**3 / 3))(np.clip(3 * x, -1, 1))),
    "hp_tanh8": _post(lambda x: np.tanh(8 * sosfilt(HP, x)), LP6K, floor_db=-100, seed=3),
    "soft": _post(lambda x: 4 * x / (1 + np.abs(4 * x))),
    "tanh2_floor": _post(lambda x: np.tanh(2 * x), floor_db=-84, seed=4),
}


# ---- 오케스트레이션 ----


def test_run_stimuli_calls_once_per_stimulus_without_concatenation():
    seen = []

    def run(x):
        seen.append(len(x))
        return np.zeros_like(x)

    out = measure.run_stimuli(run)
    assert list(out) == list(STIMS) == list(measure.OUTPUT_NAMES)
    assert seen == [len(s.signal) for s in STIMS.values()]
    for k, s in STIMS.items():
        assert out[k].dtype == np.float32
        assert len(out[k]) == len(s.signal)


def test_run_stimuli_passes_writable_float32_copy():
    def run(x):
        assert x.dtype == np.float32
        x[:] = 0.0  # 러너가 입력을 망가뜨려도 자극은 그대로여야 한다
        return x

    measure.run_stimuli(run)
    assert float(np.max(np.abs(st.build_stimuli()["s1_443"].signal))) > 0.0


@pytest.mark.parametrize(
    "bad",
    [
        lambda x: x[:-1],
        lambda x: np.full_like(x, np.nan),
        lambda x: np.zeros((len(x), 2), dtype=np.float32),
    ],
)
def test_run_stimuli_rejects_bad_outputs(bad):
    with pytest.raises(ValueError, match=f"s1_{st.S1_FREQS_HZ[0]}: "):
        measure.run_stimuli(bad)


def test_measure_silent_model_is_explicit_error():
    with pytest.raises(ValueError, match="무음"):
        measure.measure_model(lambda x: np.zeros_like(x), IRS)


def test_measure_requires_irs():
    with pytest.raises(ValueError, match="measure_outputs: "):
        measure.measure_model(LIBRARY["tanh4"], [])


@pytest.fixture(scope="module")
def library_outputs() -> dict[str, dict[str, np.ndarray]]:
    return {name: measure.run_stimuli(run) for name, run in LIBRARY.items()}


@pytest.fixture(scope="module")
def library_measurements(library_outputs):
    return {name: measure.measure_outputs(o, IRS) for name, o in library_outputs.items()}


def test_measurement_structure_and_values(library_outputs, library_measurements):
    m = library_measurements["tanh4"]
    assert set(m) == {"loudness_gain_db", "gate0", "qtech", "features"}
    assert set(m["gate0"]) == {"slope_db_per_oct", "cep_peak_db"}
    assert set(m["qtech"]) == set(qtech.METRICS)
    o = library_outputs["tanh4"]
    gain = m["loudness_gain_db"]
    from nam_map import dsp

    assert gain == pytest.approx(dsp.loudness_gain_db(o["s3"], IRS))
    assert m["qtech"] == qtech.raw_metrics(o, gain)
    a, b = STIMS["s2"].segments["burst"]
    g0 = gate0.measure(o["s2"][a + st.RF : b])
    assert m["gate0"] == {"slope_db_per_oct": g0.slope_db_per_oct, "cep_peak_db": g0.cep_peak_db}
    assert m["features"] == features.extract(o, gain)


def test_features_finite_for_whole_library(library_measurements):
    for name, m in library_measurements.items():
        f = m["features"]
        assert (len(f["high_dim"]), len(f["baseline"])) == (96, 72), name
        assert all(math.isfinite(v) for v in f["high_dim"] + f["baseline"]), name


def test_variants_skip_features(library_variants):
    for vs in library_variants.values():
        for m in vs.values():
            assert set(m) == {"loudness_gain_db", "gate0", "qtech"}


def test_measure_model_equals_outputs_path(library_outputs, library_measurements):
    assert measure.measure_model(LIBRARY["soft"], IRS) == library_measurements["soft"]


@pytest.fixture(scope="module")
def library_variants(library_outputs, library_measurements):
    return {
        name: measure.measure_variants(o, library_measurements[name]["loudness_gain_db"])
        for name, o in library_outputs.items()
    }


def test_variants_reuse_original_gain(library_variants, library_measurements):
    for name, vs in library_variants.items():
        assert list(vs) == [v.name for v in df.VARIANTS]
        for m in vs.values():
            assert m["loudness_gain_db"] == library_measurements[name]["loudness_gain_db"]


# ---- 분리: 결함 하나가 겨냥한 지표를 예상 방향으로 움직인다 ----

TARGET = {"alias": ("asr_db",), "ring": ("ring_peak_db",), "gate": ("tail_dropout_ratio",)}


def test_isolation_targeted_metric_moves_bad_way(library_variants, library_measurements):
    for name, vs in library_variants.items():
        base = library_measurements[name]["qtech"]
        for v in df.VARIANTS:
            for k in TARGET[v.kind]:
                assert vs[v.name]["qtech"][k] > base[k], (name, v.name, k)


def test_isolation_untargeted_metrics_of_gate_unchanged(library_variants, library_measurements):
    for name, vs in library_variants.items():
        base = library_measurements[name]["qtech"]
        for v in df.VARIANTS:
            if v.kind != "gate":
                continue
            got = vs[v.name]["qtech"]
            for k in ("asr_db", "ring_peak_db", "silence_rms_dbfs", "dc_db"):
                assert got[k] == base[k], (name, v.name, k)


# ---- 결함 회귀율과 무력화 ----

NEUTRALIZE = {
    "alias": qtech.COMPONENTS["asr"],
    "ring": qtech.COMPONENTS["r_ring"],
    "gate": qtech.COMPONENTS["d_dyn"],
}


def _regression_rates(library_measurements, library_variants, neutral=()):
    def raw(m):
        r = dict(m["qtech"])
        for k in neutral:
            r[k] = 0.0  # 원본·변형 모두 같은 상수로 덮는다
        return r

    cal = qtech.calibrate([raw(m) for m in library_measurements.values()])
    hits: dict[str, list[bool]] = {"alias": [], "ring": [], "gate": []}
    for name, vs in library_variants.items():
        q0 = qtech.score(raw(library_measurements[name]), cal).log_q
        for v in df.VARIANTS:
            hits[v.kind].append(qtech.score(raw(vs[v.name]), cal).log_q < q0)
    return {k: sum(h) / len(h) for k, h in hits.items()}


def test_full_qtech_regression_rate_at_least_95(library_measurements, library_variants):
    rates = _regression_rates(library_measurements, library_variants)
    assert set(rates) == {"alias", "ring", "gate"}
    assert all(r >= 0.95 for r in rates.values()), rates


@pytest.mark.parametrize("kind", ["alias", "ring", "gate"])
def test_neutralizing_target_metric_drops_regression_below_95(
    kind, library_measurements, library_variants
):
    rates = _regression_rates(library_measurements, library_variants, NEUTRALIZE[kind])
    assert rates[kind] < 0.95
    assert math.isfinite(rates[kind])


# ---- 입력 기준 맞춤 ----


@pytest.mark.parametrize("delta_db", [-10.9, 5.5])
def test_matched_features_are_those_of_a_model_with_the_input_gain_built_in(delta_db):
    run = LIBRARY["tanh1.5"]
    g = np.float32(10 ** (delta_db / 20))
    boosted = measure.run_stimuli(lambda x: run(x * g))
    want = features.extract(boosted, dsp.loudness_gain_db(boosted["s3"], IRS))
    assert measure.matched_features(run, IRS, delta_db) == want


def test_matched_features_without_a_shift_are_the_plain_features(library_measurements):
    got = measure.matched_features(LIBRARY["tanh1.5"], IRS, 0.0)
    assert got == library_measurements["tanh1.5"]["features"]


def test_matched_features_run_only_the_feature_stimuli():
    lengths = []

    def run(x):
        lengths.append(len(x))
        return np.tanh(x).astype(np.float32)

    measure.matched_features(run, IRS, 3.0)
    assert sorted(lengths) == sorted(len(STIMS[k].signal) for k in features.FEATURE_STIMULI)
