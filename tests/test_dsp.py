"""DSP 기본 측정(dsp) 테스트."""

import numpy as np
import pytest
import soundfile as sf
from scipy.signal import butter, resample_poly, sosfilt

from nam_map import dsp

FS = 48000


def _noise(n: int = 2 * FS, seed: int = 0) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal(n) * 0.1


# ---- 입력 검증 ----


@pytest.mark.parametrize(
    "bad",
    [np.array([]), np.zeros((10, 2)), np.array([0.0, np.nan, 1.0]), np.array([np.inf, 0.0])],
)
def test_check_signal_rejects(bad):
    with pytest.raises(ValueError):
        dsp.check_signal(bad)


def test_check_signal_returns_float64_copy():
    x = np.arange(4, dtype=np.float32)
    y = dsp.check_signal(x)
    assert y.dtype == np.float64
    np.testing.assert_array_equal(y, [0.0, 1.0, 2.0, 3.0])


@pytest.mark.parametrize(
    "fn",
    [
        dsp.spectral_slope_db_per_oct,
        dsp.cepstrum_peak,
        dsp.erb_band_db,
        dsp.integrated_loudness,
    ],
)
def test_silence_is_explicit_error(fn):
    with pytest.raises(ValueError, match="무음"):
        fn(np.zeros(2 * FS))


def test_too_short_for_welch_errors():
    with pytest.raises(ValueError):
        dsp.spectral_slope_db_per_oct(_noise(1000))


# ---- ERB ----


def test_erb_edges_equally_spaced_in_erb_rate():
    e = dsp.erb_band_edges()
    assert len(e) == dsp.N_ERB + 1 == 33
    assert e[0] == pytest.approx(50.0)
    assert e[-1] == pytest.approx(12000.0)
    rate = 21.4 * np.log10(1 + 0.00437 * e)
    np.testing.assert_allclose(np.diff(rate), np.diff(rate)[0], rtol=1e-9)


def test_erb_band_db_flat_noise_and_sine_band():
    flat = dsp.erb_band_db(_noise(4 * FS))
    assert flat.shape == (32,)
    assert float(np.max(np.abs(flat - np.median(flat)))) < 1.5
    t = np.arange(FS) / FS
    sine = dsp.erb_band_db(np.sin(2 * np.pi * 1000 * t))
    e = dsp.erb_band_edges()
    band = int(np.searchsorted(e, 1000.0)) - 1
    assert int(np.argmax(sine)) == band


# ---- 기울기 ----


def test_slope_flat_noise_near_zero():
    assert abs(dsp.spectral_slope_db_per_oct(_noise())) < 1.0


def test_slope_lp4_5k_steeper_than_minus_18():
    sos = butter(4, 5000, fs=FS, output="sos")
    assert dsp.spectral_slope_db_per_oct(sosfilt(sos, _noise())) < -18.0


def test_slope_is_scale_invariant():
    x = _noise()
    assert dsp.spectral_slope_db_per_oct(x) == pytest.approx(
        dsp.spectral_slope_db_per_oct(x * 1e-3), abs=1e-6
    )


# ---- 켑스트럼 ----


def test_cepstrum_delayed_copy_peaks_at_1ms():
    x = _noise()
    d = FS // 1000
    y = x.copy()
    y[d:] += 0.5 * x[:-d]
    peak_db, q = dsp.cepstrum_peak(y)
    base_db, _ = dsp.cepstrum_peak(x)
    assert q == pytest.approx(1e-3, abs=0.05e-3)
    assert peak_db - base_db > 10.0


@pytest.mark.parametrize("delay_ms", [0.5, 2.5, 3.8])
def test_cepstrum_tracks_delay_in_window(delay_ms):
    x = _noise()
    d = round(delay_ms * FS / 1000)
    y = x.copy()
    y[d:] += 0.5 * x[:-d]
    _, q = dsp.cepstrum_peak(y)
    assert q == pytest.approx(d / FS, abs=0.05e-3)


# ---- 라우드니스 ----


def test_loudness_gain_brings_conv_output_to_target():
    y = _noise(4 * FS)
    ir = np.zeros(256)
    ir[0] = 1.0
    g = dsp.loudness_gain_db(y, [ir])
    assert dsp.integrated_loudness(y * 10 ** (g / 20)) == pytest.approx(dsp.TARGET_LUFS, abs=0.01)


def test_loudness_gain_is_mean_of_per_ir_gains():
    y = _noise(4 * FS)
    ir_a = np.zeros(256)
    ir_a[0] = 1.0
    ir_b = 0.5 * ir_a
    g_a = dsp.loudness_gain_db(y, [ir_a])
    g_b = dsp.loudness_gain_db(y, [ir_b])
    assert g_b - g_a == pytest.approx(-20 * np.log10(0.5), abs=1e-6)
    assert dsp.loudness_gain_db(y, [ir_a, ir_b]) == pytest.approx((g_a + g_b) / 2, abs=1e-9)


def test_loudness_gain_requires_irs():
    with pytest.raises(ValueError):
        dsp.loudness_gain_db(_noise(), [])


# ---- 기준 IR 대역 가중 ----


def _delta(n: int = 1024) -> np.ndarray:
    h = np.zeros(n)
    h[0] = 1.0
    return h


def test_band_weights_flat_ir_all_ones():
    np.testing.assert_allclose(dsp.reference_band_weights([_delta()]), np.ones(32), rtol=1e-9)


def test_band_weights_mean_of_linear_powers_normalized_and_floored():
    sos = butter(4, 1000, fs=FS, output="sos")
    lp = sosfilt(sos, _delta(8192))
    irs = [_delta(8192), lp]
    lin = np.mean([10 ** (dsp.erb_band_db(h, nfft=FS) / 10) for h in irs], axis=0)
    expected = np.maximum(lin / lin.max(), dsp.BAND_WEIGHT_FLOOR)
    w = dsp.reference_band_weights(irs)
    np.testing.assert_allclose(w, expected, rtol=1e-9)
    assert w.max() == pytest.approx(1.0)
    # 저역통과 IR 하나만이면 고역 밴드가 바닥값 0.1로 묶인다
    w_lp = dsp.reference_band_weights([lp])
    assert w_lp[-1] == dsp.BAND_WEIGHT_FLOOR == 0.1


def test_band_weights_requires_irs():
    with pytest.raises(ValueError):
        dsp.reference_band_weights([])


# ---- IR 로더·포함 기준 ----


def _decaying_ir(n: int, seed: int = 1) -> np.ndarray:
    t = np.arange(n)
    return np.random.default_rng(seed).standard_normal(n) * np.exp(-t / (0.01 * FS))


def test_load_irs_resamples_to_48k(tmp_path):
    ir = _decaying_ir(4410)
    p = tmp_path / "a.wav"
    sf.write(p, ir, 44100, subtype="FLOAT")
    q = tmp_path / "b.wav"
    sf.write(q, ir, 48000, subtype="FLOAT")
    a, b = dsp.load_irs([p, q])
    np.testing.assert_allclose(a, resample_poly(ir, 160, 147), atol=1e-6)
    np.testing.assert_allclose(b, ir, atol=1e-6)


def test_load_irs_missing_file_errors(tmp_path):
    with pytest.raises(FileNotFoundError):
        dsp.load_irs([tmp_path / "nope.wav"])


def test_load_irs_stereo_errors(tmp_path):
    p = tmp_path / "st.wav"
    sf.write(p, np.zeros((100, 2)), 48000)
    with pytest.raises(ValueError, match="mono"):
        dsp.load_irs([p])


def test_load_irs_empty_list_errors():
    with pytest.raises(ValueError):
        dsp.load_irs([])


def test_is_cab_ir():
    assert dsp.is_cab_ir(_decaying_ir(FS // 2)) is True
    long_ir = np.zeros(FS + 1)
    long_ir[0] = 1.0
    assert dsp.is_cab_ir(long_ir) is False  # 1 s 초과
    spread = np.random.default_rng(2).standard_normal(FS // 2)  # 에너지가 500 ms에 고루 퍼짐
    assert dsp.is_cab_ir(spread) is False
    edge = np.zeros(FS)
    edge[0] = 1.0  # 정확히 1 s, 에너지 전부 첫 샘플
    assert dsp.is_cab_ir(edge) is True
