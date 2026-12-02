"""자극 합성(stimuli) 테스트."""

import numpy as np
import pytest

from nam_map import stimuli as st


@pytest.fixture(scope="module")
def stims() -> dict[str, st.Stimulus]:
    return st.build_stimuli()


def test_constants_pinned():
    assert st.FS == 48000
    assert st.RF == 6347
    assert st.ANALYSIS_LEN == 48000
    assert st.S1_FREQS_HZ == (443, 1249, 2633)
    assert st.S3_LEVELS_DBFS == tuple(range(-42, 1, 3))
    assert len(st.S3_LEVELS_DBFS) == 15
    assert st.FEATURE_SINE_HZ == 109
    assert st.FEATURE_SINE_LEVELS_DBFS == (-30, -20, -10, -3)
    assert st.FEATURE_NOISE_LEVELS_DBFS == (-20, -12, -6)


def test_stimulus_names_and_dtype(stims):
    expected = (
        [f"s1_{f}" for f in st.S1_FREQS_HZ]
        + ["s2", "s3"]
        + [f"feat_sine_{lv}" for lv in st.FEATURE_SINE_LEVELS_DBFS]
        + [f"feat_noise_{lv}" for lv in st.FEATURE_NOISE_LEVELS_DBFS]
    )
    assert list(stims) == expected
    for s in stims.values():
        assert s.signal.dtype == np.float32
        assert s.signal.ndim == 1
        assert bool(np.all(np.isfinite(s.signal)))
        assert s.signal.flags.writeable is False


def test_deterministic():
    a = st.build_stimuli()
    b = st.build_stimuli()
    for name in a:
        np.testing.assert_array_equal(a[name].signal, b[name].signal)


def test_total_duration_budget(stims):
    total_s = sum(len(s.signal) for s in stims.values()) / st.FS
    assert total_s == pytest.approx(st.total_duration_s())
    assert total_s <= 70.0


@pytest.mark.parametrize("name", ["s1_443", "s1_1249", "s1_2633", "feat_sine_-3"])
def test_sine_window_is_exact_integer_hz(stims, name):
    s = stims[name]
    a, b = s.segments["analysis"]
    assert (a, b) == (st.RF, st.RF + st.ANALYSIS_LEN)
    assert len(s.signal) == st.RF + st.ANALYSIS_LEN
    w = s.signal[a:b].astype(np.float64)
    p = np.abs(np.fft.rfft(w)) ** 2
    f0 = s.f0_hz
    # 정수 Hz → 1 Hz 빈에 정확히 놓여 누설이 없다
    assert p[f0] / p.sum() > 1 - 1e-9


def test_sine_levels(stims):
    for lv in st.FEATURE_SINE_LEVELS_DBFS:
        peak = float(np.max(np.abs(stims[f"feat_sine_{lv}"].signal)))
        assert 20 * np.log10(peak) == pytest.approx(lv, abs=0.01)
    peak = float(np.max(np.abs(stims["s1_443"].signal)))
    assert 20 * np.log10(peak) == pytest.approx(st.S1_LEVEL_DBFS, abs=0.01)


def test_noise_levels_rms_and_band(stims):
    for lv in st.FEATURE_NOISE_LEVELS_DBFS:
        s = stims[f"feat_noise_{lv}"]
        a, b = s.segments["analysis"]
        assert (a, b) == (st.RF, st.RF + st.ANALYSIS_LEN)
        w = s.signal[a:b].astype(np.float64)
        assert 20 * np.log10(np.sqrt(np.mean(w**2))) == pytest.approx(lv, abs=0.3)


def test_s2_segments(stims):
    s = stims["s2"]
    seg = s.segments
    assert seg["silence"] == (0, 2 * st.FS)
    assert seg["burst"] == (2 * st.FS, 4 * st.FS)
    assert seg["tail"] == (4 * st.FS, len(s.signal))
    x = s.signal.astype(np.float64)
    assert float(np.max(np.abs(x[slice(*seg["silence"])]))) == 0.0
    assert float(np.max(np.abs(x[slice(*seg["tail"])]))) == 0.0
    burst = x[slice(*seg["burst"])]
    rms_db = 20 * np.log10(np.sqrt(np.mean(burst**2)))
    assert rms_db == pytest.approx(st.S2_NOISE_RMS_DBFS, abs=0.3)
    # 급격한 컷오프: 버스트 마지막 샘플 근처까지 에너지가 있다
    assert float(np.sqrt(np.mean(burst[-480:] ** 2))) > 0.5 * float(np.sqrt(np.mean(burst**2)))
    # 대역 제한: 18 kHz 위 에너지는 버스트 전체의 1e-6 미만, 20 Hz~18 kHz 대역은 평탄
    p = np.abs(np.fft.rfft(burst)) ** 2
    f = np.fft.rfftfreq(len(burst), 1 / st.FS)
    assert p[f > 18500].sum() / p.sum() < 1e-6
    assert p[f < 15].sum() / p.sum() < 1e-6


def test_s3_notes_layout(stims):
    s = stims["s3"]
    notes = s.notes
    assert len(notes) == len(st.S3_ARTICULATIONS) * len(st.S3_LEVELS_DBFS) + 1
    # 순서: 주법별 15레벨, 마지막이 감쇠 음
    expected_keys = [(art, lv) for art in st.S3_ARTICULATIONS for lv in st.S3_LEVELS_DBFS] + [
        ("decay", 0)
    ]
    assert [(n.articulation, n.level_dbfs) for n in notes] == expected_keys
    ends = [n.end for n in notes]
    starts = [n.start for n in notes]
    assert starts[0] == st.RF
    assert starts[1:] == ends[:-1]
    assert ends[-1] == len(s.signal)
    assert notes[-1].end - notes[-1].start == int(st.S3_DECAY_S * st.FS)
    x = s.signal.astype(np.float64)
    assert float(np.max(np.abs(x[: st.RF]))) == 0.0
    for n in notes:
        peak = float(np.max(np.abs(x[n.start : n.end])))
        assert 20 * np.log10(peak) == pytest.approx(n.level_dbfs, abs=0.01)


def test_s3_decay_note_falls_about_100_db(stims):
    s = stims["s3"]
    d = s.notes[-1]
    x = s.signal[d.start : d.end].astype(np.float64)
    blk = st.FS // 10
    first = np.sqrt(np.mean(x[:blk] ** 2))
    last = np.sqrt(np.mean(x[-blk:] ** 2))
    assert 20 * np.log10(last / first) < -90


def test_same_excitation_across_levels(stims):
    s = stims["s3"]
    notes = [n for n in s.notes if n.articulation == "chord"]
    x = s.signal.astype(np.float64)
    a = x[notes[0].start : notes[0].end] / 10 ** (notes[0].level_dbfs / 20)
    b = x[notes[-1].start : notes[-1].end] / 10 ** (notes[-1].level_dbfs / 20)
    np.testing.assert_allclose(a, b, atol=1e-6)
