"""특징 추출(계획 3.6): 96D 고차원·72D 기준선, 합성 앰프로 확인."""

from itertools import pairwise

import numpy as np
import pytest
from scipy.signal import butter, lfilter, sosfilt, sosfreqz

from nam_map import dsp, features, measure
from nam_map import stimuli as st

FS = st.FS
STIMS = st.build_stimuli()
LP2K = butter(2, 2000, fs=FS, output="sos")


def _run(fn):
    return measure.run_stimuli(lambda x: fn(x.astype(np.float64)).astype(np.float32))


@pytest.fixture(scope="module")
def identity():
    return _run(lambda x: x)


@pytest.fixture(scope="module")
def tanh8():
    return _run(lambda x: np.tanh(8 * x))


@pytest.fixture(scope="module")
def lowpass():
    return _run(lambda x: sosfilt(LP2K, x))


def _vec(outputs, gain_db=0.0):
    f = features.extract(outputs, gain_db)
    return np.array(f["high_dim"]), np.array(f["baseline"])


def _idx(name):
    return features.NAMES.index(name)


# ---- 이름·블록 ----


def test_dimension_names_and_blocks():
    assert len(features.NAMES) == 96 == len(set(features.NAMES))
    assert len(features.BASELINE_NAMES) == 72 == len(set(features.BASELINE_NAMES))
    sizes = {k: s.stop - s.start for k, s in features.BLOCKS.items()}
    assert sizes == {"harm": 36, "dyn": 16, "touch": 12, "lin": 32}
    assert [features.BLOCKS[k].start for k in ("harm", "dyn", "touch", "lin")] == [0, 36, 52, 64]
    assert {k: (s.start, s.stop) for k, s in features.BASELINE_BLOCKS.items()} == {
        "erb": (0, 64),
        "harm": (64, 72),
    }
    for k, s in features.BLOCKS.items():
        assert all(n.startswith(f"{k}_") for n in features.NAMES[s])


# ---- S_harm ----


def test_harmonics_db_of_known_partials():
    n = np.arange(FS)
    f0 = st.FEATURE_SINE_HZ
    x = np.sin(2 * np.pi * f0 * n / FS) + 0.1 * np.sin(2 * np.pi * 3 * f0 * n / FS)
    h = features.harmonics_db(x, f0)
    assert h.shape == (9,)
    assert h[1] == pytest.approx(-20.0, abs=1e-6)  # H3 re H1
    assert h[0] == pytest.approx(features.HARM_FLOOR_DB, abs=1e-3)  # H2 수치 0 → 바닥


def test_harmonics_db_rejects_silence_and_bad_length():
    with pytest.raises(ValueError, match="H1"):
        features.harmonics_db(np.zeros(FS), st.FEATURE_SINE_HZ)
    with pytest.raises(ValueError, match=f"창 길이 {FS - 1}"):
        features.harmonics_db(np.ones(FS - 1), st.FEATURE_SINE_HZ)
    with pytest.raises(ValueError, match="harmonics window: 길이 0"):
        features.harmonics_db(np.array([]), st.FEATURE_SINE_HZ)


def test_tanh_h3_grows_with_level(tanh8):
    hd, _ = _vec(tanh8)
    h3 = [hd[_idx(f"harm_{lv}dB_h3")] for lv in st.FEATURE_SINE_LEVELS_DBFS]
    assert all(b > a for a, b in pairwise(h3)), h3


def test_linear_model_harmonics_at_floor_and_all_finite(identity):
    hd, bl = _vec(identity)
    assert np.all(np.isfinite(hd))
    assert np.all(np.isfinite(bl))
    harm = hd[features.BLOCKS["harm"]]
    np.testing.assert_allclose(harm, features.HARM_FLOOR_DB, atol=0.5)


# ---- S_lin ----


def test_filtered_noise_erb_curve_recovered(lowpass):
    hd, _ = _vec(lowpass)
    edges = dsp.erb_band_edges()
    expected = []
    for lo, hi in pairwise(edges):
        f = np.arange(np.ceil(lo), hi)
        _, h = sosfreqz(LP2K, worN=f, fs=FS)
        expected.append(10 * np.log10(np.mean(np.abs(h) ** 2)))
    np.testing.assert_allclose(hd[features.BLOCKS["lin"]], expected, atol=0.5)


def test_gain_shifts_lin_only(lowpass):
    a, ab = _vec(lowpass, 0.0)
    b, bb = _vec(lowpass, 6.0)
    lin = features.BLOCKS["lin"]
    np.testing.assert_allclose(b[lin] - a[lin], 6.0, atol=1e-9)
    np.testing.assert_allclose(b[features.BLOCKS["harm"]], a[features.BLOCKS["harm"]], atol=1e-9)
    np.testing.assert_allclose(bb[:64] - ab[:64], 6.0, atol=1e-9)


def test_erb_transfer_floor_when_output_band_is_empty():
    x = st.band_noise(FS, 1)
    y = sosfilt(butter(8, 200, fs=FS, output="sos"), x)
    spec = np.fft.rfft(y)
    spec[np.fft.rfftfreq(FS, 1 / FS) > 1000] = 0  # 1 kHz 위 밴드 전력 정확히 0
    t = features.erb_transfer_db(np.fft.irfft(spec, FS), x)
    assert np.all(np.isfinite(t))
    hi = dsp.erb_band_edges()[:-1] > 1100
    np.testing.assert_allclose(t[hi], features.LIN_FLOOR_DB, atol=1.0)


# ---- 기준선 ----


def test_baseline_layout_matches_components(tanh8):
    hd, bl = _vec(tanh8, 1.5)
    stims = STIMS
    g = 10 ** (1.5 / 20)
    for j, lv in enumerate(features.BASELINE_NOISE_DBFS):
        a, b = stims[f"feat_noise_{lv}"].segments["analysis"]
        want = features.erb_transfer_db(
            tanh8[f"feat_noise_{lv}"][a:b].astype(np.float64) * g,
            stims[f"feat_noise_{lv}"].signal[a:b].astype(np.float64),
        )
        np.testing.assert_allclose(bl[32 * j : 32 * (j + 1)], want)
    want_h = [
        hd[_idx(f"harm_{lv}dB_h{k}")] for lv in features.BASELINE_SINE_DBFS for k in (2, 3, 4, 5)
    ]
    np.testing.assert_allclose(bl[64:], want_h)
    assert features.BASELINE_NAMES[64] == f"base_harm_{features.BASELINE_SINE_DBFS[0]}dB_h2"


# ---- S_dyn·S_touch ----


def test_decay_log10_tau_recovers_exponential():
    tau = 0.05
    t = np.arange(200) * features.ENV_HOP_S
    env_db = 20 * np.log10(np.exp(-t / tau))
    assert features.decay_log10_tau(env_db) == pytest.approx(np.log10(tau), abs=1e-6)


def test_decay_log10_tau_clamps_non_decaying_and_short():
    lo, hi = np.log10(features.TAU_RANGE_S[0]), np.log10(features.TAU_RANGE_S[1])
    assert features.decay_log10_tau(np.zeros(50)) == pytest.approx(hi)
    assert features.decay_log10_tau(np.array([0.0])) == pytest.approx(lo)


def test_recovery_log10_tau_known_curve():
    tau = 0.04
    t = np.arange(300) * features.ENV_HOP_S
    g = -6.0 * np.exp(-t / tau)  # 최솟값 −6 dB에서 0 dB로 회복
    # 63.2% 회복 시점 = τ (격자 반올림 이내)
    got = 10 ** features.recovery_log10_tau(g)
    assert got == pytest.approx(tau, abs=features.ENV_HOP_S)
    assert features.recovery_log10_tau(np.zeros(300)) == pytest.approx(
        np.log10(features.TAU_RANGE_S[0])
    )


def test_linear_model_touch_and_dyn_neutral(identity):
    hd, _ = _vec(identity)
    for art in st.S3_ARTICULATIONS:
        # float32 반올림 차이가 −120 dB 바닥에 살짝 얹힌다
        assert hd[_idx(f"touch_{art}_distortion_slope")] == pytest.approx(0.0, abs=1e-4)
        assert hd[_idx(f"touch_{art}_cleanup_residual_db")] == pytest.approx(0.0, abs=1e-2)
        assert hd[_idx(f"touch_{art}_breakup_dbfs")] == features.NO_BREAKUP_DBFS
    for lo, hi in features.DYN_BANDS_HZ:
        assert hd[_idx(f"dyn_{lo}-{hi}Hz_attack_crest_db")] == pytest.approx(0.0, abs=1e-6)
        # float32 자극 반올림·대역 필터 수치 오차 수준(39 dB 범위에서 0.04 dB 미만)
        assert hd[_idx(f"dyn_{lo}-{hi}Hz_compression_curvature")] == pytest.approx(0.0, abs=1e-4)


def test_saturating_model_breaks_up_and_compresses(tanh8):
    sat, _ = _vec(tanh8)
    for art in st.S3_ARTICULATIONS:
        assert sat[_idx(f"touch_{art}_breakup_dbfs")] < features.NO_BREAKUP_DBFS
        assert sat[_idx(f"touch_{art}_distortion_slope")] > 0
    crest = [sat[_idx(f"dyn_{lo}-{hi}Hz_attack_crest_db")] for lo, hi in features.DYN_BANDS_HZ]
    assert np.mean(crest) < 0


def _sustainer(x):
    """피드포워드 압축(이득 ∝ 포락선^−½): 꼬리를 끌어올려 감쇠를 늦춘다."""
    a = np.exp(-1 / (0.02 * FS))
    env = lfilter([1 - a], [1, -a], np.abs(x))
    return x / np.sqrt(env + 1e-3)


def test_sustain_compressor_lengthens_palm_decay(identity):
    a, _ = _vec(identity)
    b, _ = _vec(_run(_sustainer))
    for lo, hi in features.DYN_BANDS_HZ:
        k = _idx(f"dyn_{lo}-{hi}Hz_palm_decay_log10tau")
        assert b[k] > a[k]


# ---- 입력 검증 ----


def test_extract_rejects_missing_output_bad_gain_and_silence(identity):
    bad = dict(identity)
    del bad["feat_noise_-12"]
    with pytest.raises(ValueError, match="feat_noise_-12"):
        features.extract(bad, 0.0)
    with pytest.raises(ValueError, match="gain"):
        features.extract(identity, float("nan"))
    silent = {k: np.zeros_like(v) for k, v in identity.items()}
    with pytest.raises(ValueError, match="H1 전력 0"):
        features.extract(silent, 0.0)
    nan = dict(identity)
    nan["s3"] = np.full_like(identity["s3"], np.nan)
    with pytest.raises(ValueError, match="NaN"):
        features.extract(nan, 0.0)
