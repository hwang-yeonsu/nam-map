"""Q_tech 지표·시그모이드·조합 테스트."""

import json
import math

import numpy as np
import pytest

from nam_map import qtech
from nam_map import stimuli as st

FS = st.FS
STIMS = st.build_stimuli()


def _s1_window(f0: int = 443) -> np.ndarray:
    s = STIMS[f"s1_{f0}"]
    a, b = s.segments["analysis"]
    return s.signal[a:b].astype(np.float64)


# ---- 시그모이드 ----


def test_sigmoid_direction_and_range():
    p = qtech.SigmoidParams(tau=0.0, s=2.0)
    xs = np.linspace(-50, 50, 101)
    v = np.array([qtech.sigmoid(x, p) for x in xs])
    assert qtech.sigmoid(0.0, p) == 0.5
    assert bool(np.all(np.diff(v) <= 0))  # 낮을수록 좋은 지표 → x가 커지면 σ는 줄어든다
    assert bool(np.all((v >= 0) & (v <= 1)))
    assert qtech.sigmoid(-1.0, p) > 0.5 > qtech.sigmoid(1.0, p)


def test_log_sigmoid_is_finite_and_strict_at_extremes():
    p = qtech.SigmoidParams(tau=0.0, s=1.0)
    assert qtech.log_sigmoid(1e4, p) == pytest.approx(-1e4)
    # σ가 float64에서 1.0으로 포화되는 영역에서도 log σ는 엄격히 감소한다
    assert qtech.log_sigmoid(-40.0, p) > qtech.log_sigmoid(-39.0, p)
    assert qtech.sigmoid(-40.0, p) == qtech.sigmoid(-39.0, p) == 1.0


def test_fit_sigmoid_symmetric_quartiles_exact():
    vals = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    p = qtech.fit_sigmoid(vals, iqr_floor=0.1)
    p25, p75 = np.percentile(vals, [25, 75])
    assert p.tau == np.median(vals)
    assert qtech.sigmoid(p25, p) == pytest.approx(0.75)
    assert qtech.sigmoid(p75, p) == pytest.approx(0.25)


def test_fit_sigmoid_degenerate_iqr_uses_floor():
    vals = np.zeros(20)
    p = qtech.fit_sigmoid(vals, iqr_floor=0.05)
    assert p.tau == 0.0
    assert p.s == pytest.approx(2 * math.log(3) / 0.05)
    assert math.isfinite(p.s)
    # 바닥 폭만큼 떨어진 값은 σ = 1/(1+9)
    assert qtech.sigmoid(0.05, p) == pytest.approx(0.1)


def test_fit_sigmoid_iqr_below_floor_uses_floor():
    vals = np.array([0.0, 0.0, 0.0, 0.001, 0.001, 0.001])
    p = qtech.fit_sigmoid(vals, iqr_floor=0.5)
    assert p.s == pytest.approx(2 * math.log(3) / 0.5)


@pytest.mark.parametrize("bad", [np.array([]), np.array([1.0, np.nan])])
def test_fit_sigmoid_rejects_bad_input(bad):
    with pytest.raises(ValueError):
        qtech.fit_sigmoid(bad, iqr_floor=1.0)


def test_iqr_floor_constants_pinned():
    assert qtech.IQR_FLOOR == {
        "asr_db": 1.0,
        "ring_peak_db": 1.0,
        "silence_rms_dbfs": 3.0,
        "dc_db": 3.0,
        "mono_violation_rate": 1 / 42,
        "tail_dropout_ratio": 0.01,
    }
    assert set(qtech.IQR_FLOOR) == set(qtech.METRICS)
    n_steps = len(st.S3_ARTICULATIONS) * (len(st.S3_LEVELS_DBFS) - 1)
    assert qtech.IQR_FLOOR["mono_violation_rate"] == 1 / n_steps


# ---- 조정·저장 ----


def _raw(**over) -> dict[str, float]:
    base = dict.fromkeys(qtech.METRICS, 0.0)
    base.update(over)
    return base


def test_calibrate_uses_median_and_floor_per_metric():
    rows = [_raw(asr_db=v, dc_db=-100.0) for v in (-80.0, -70.0, -60.0, -50.0, -40.0)]
    cal = qtech.calibrate(rows)
    assert set(cal) == set(qtech.METRICS)
    assert cal["asr_db"].tau == -60.0
    assert cal["asr_db"].s == pytest.approx(2 * math.log(3) / 20.0)
    assert cal["dc_db"].s == pytest.approx(2 * math.log(3) / qtech.IQR_FLOOR["dc_db"])


def test_calibrate_rejects_missing_metric_and_empty():
    with pytest.raises(ValueError):
        qtech.calibrate([])
    with pytest.raises(ValueError, match="asr_db"):
        qtech.calibrate([{k: 0.0 for k in qtech.METRICS if k != "asr_db"}])


def test_calibration_json_roundtrip(tmp_path):
    cal = qtech.calibrate([_raw(asr_db=float(i)) for i in range(5)])
    path = tmp_path / "qtech.json"
    qtech.save_calibration(cal, path)
    loaded = json.loads(path.read_text())
    assert set(loaded) == set(qtech.METRICS)
    assert loaded["asr_db"] == {"tau": cal["asr_db"].tau, "s": cal["asr_db"].s}
    assert qtech.load_calibration(path) == cal


def test_load_calibration_rejects_bad_file(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"asr_db": {"tau": 0.0, "s": 1.0}}))
    with pytest.raises(ValueError):
        qtech.load_calibration(path)
    with pytest.raises(FileNotFoundError):
        qtech.load_calibration(tmp_path / "missing.json")


# ---- 조합 ----


def test_qtech_combination_formula():
    cal = {k: qtech.SigmoidParams(tau=0.0, s=1.0) for k in qtech.METRICS}
    raw = _raw(
        asr_db=1.0,
        ring_peak_db=-1.0,
        silence_rms_dbfs=0.5,
        dc_db=2.0,
        mono_violation_rate=0.0,
        tail_dropout_ratio=3.0,
    )
    sig = {k: 1 / (1 + math.exp(raw[k])) for k in qtech.METRICS}
    ring = (sig["ring_peak_db"] * sig["silence_rms_dbfs"] * sig["dc_db"]) ** (1 / 3)
    dyn = (sig["mono_violation_rate"] * sig["tail_dropout_ratio"]) ** 0.5
    w = [0.35 / 0.85, 0.25 / 0.85, 0.25 / 0.85]
    expected = 100 * sig["asr_db"] ** w[0] * ring ** w[1] * dyn ** w[2]
    r = qtech.score(raw, cal)
    assert r.q == pytest.approx(expected, rel=1e-12)
    assert r.log_q == pytest.approx(math.log(expected), rel=1e-12)
    assert r.components == pytest.approx({"asr": sig["asr_db"], "r_ring": ring, "d_dyn": dyn})
    assert qtech.WEIGHTS == pytest.approx({"asr": w[0], "r_ring": w[1], "d_dyn": w[2]})


def test_qtech_bounds():
    cal = {k: qtech.SigmoidParams(tau=0.0, s=1.0) for k in qtech.METRICS}
    best = qtech.score(_raw(**dict.fromkeys(qtech.METRICS, -1e6)), cal)
    worst = qtech.score(_raw(**dict.fromkeys(qtech.METRICS, 1e6)), cal)
    assert best.q == 100.0
    assert worst.q == 0.0
    assert math.isfinite(worst.log_q)


# ---- 원시 지표 ----


def test_asr_hard_clip_worse_than_tanh():
    x = _s1_window()
    a_tanh = qtech.asr_db(np.tanh(4 * x), 443)
    a_clip = qtech.asr_db(np.clip(4 * x, -1, 1), 443)
    assert a_clip > a_tanh + 10


def test_asr_clean_sine_hits_floor():
    assert qtech.asr_db(_s1_window(), 443) == pytest.approx(qtech.ASR_FLOOR_DB, abs=10)


def test_asr_requires_exact_window():
    with pytest.raises(ValueError):
        qtech.asr_db(np.ones(FS - 1), 443)
    with pytest.raises(ValueError, match="무음"):
        qtech.asr_db(np.zeros(FS), 443)


def _burst(y_fn=lambda x: np.tanh(2 * x)) -> np.ndarray:
    s = STIMS["s2"]
    a, b = s.segments["burst"]
    return y_fn(s.signal[a + st.RF : b].astype(np.float64))


def test_ring_peak_increases_with_10k_resonance():
    y = _burst()
    t = np.arange(int(0.1 * FS)) / FS
    h = np.sin(2 * np.pi * 10000 * t) * np.exp(-t * np.log(1000) / 0.1)
    r = np.convolve(y, h)[: len(y)]
    r *= 10 ** (-18 / 20) * np.sqrt(np.mean(y**2) / np.mean(r**2))
    clean, rung = qtech.ring_peak_db(y), qtech.ring_peak_db(y + r)
    assert rung > clean + 3
    # 합성 지표 R_ring도 나빠진다
    cal = {k: qtech.SigmoidParams(tau=clean, s=1.0) for k in qtech.METRICS}
    r0 = qtech.score(_raw(ring_peak_db=clean), cal).components["r_ring"]
    r1 = qtech.score(_raw(ring_peak_db=rung), cal).components["r_ring"]
    assert r1 < r0


def test_silence_rms_and_dc_levels():
    assert qtech.silence_rms_dbfs(np.zeros(1000)) == pytest.approx(
        20 * math.log10(qtech.LEVEL_FLOOR)
    )
    assert qtech.silence_rms_dbfs(np.full(1000, 0.01)) == pytest.approx(
        20 * math.log10(0.01 + qtech.LEVEL_FLOOR)
    )
    assert qtech.dc_db(np.full(1000, -0.001)) == pytest.approx(
        20 * math.log10(0.001 + qtech.LEVEL_FLOOR)
    )


def test_mono_violation_rate():
    rms = np.array([[1.0, 2.0, 3.0], [1.0, 0.5, 3.0]])  # dB, 위반 1 / 4
    assert qtech.mono_violation_rate(rms) == 0.25
    assert qtech.mono_violation_rate(np.array([[0.0, 1.0, 1.0]])) == 0.0


def _s3_out(fn=lambda x: np.tanh(2 * x)) -> tuple[np.ndarray, tuple[st.Note, ...]]:
    s = STIMS["s3"]
    return fn(s.signal.astype(np.float64)), s.notes


def test_tail_dropout_zero_for_smooth_decay_and_positive_when_gated():
    y, notes = _s3_out()
    assert qtech.tail_dropout_ratio(y, notes) == 0.0
    d = notes[-1]
    g = y.copy()
    blk = FS // 100
    start = d.start + 4 * FS  # 감쇠 음의 깊은 꼬리
    for k in range(0, 40, 4):
        g[start + k * blk : start + (k + 2) * blk] = 0.0
    r = qtech.tail_dropout_ratio(g, notes)
    assert 0.0 < r < 1.0


def test_tail_dropout_ignores_cut_without_recovery():
    y, notes = _s3_out()
    d = notes[-1]
    g = y.copy()
    g[d.start + 4 * FS :] = 0.0  # 끝까지 닫힘 → 회복 없음 → 끊김 아님
    assert qtech.tail_dropout_ratio(g, notes) == 0.0


def test_tail_dropout_does_not_count_frames_without_10_ms_of_history():
    # 피크 바로 뒤(앞 10 ms 안)에 꼬리가 시작되는 짧은 클릭: 회복이 없으니 끊김도 없다(이슈 #4)
    y = np.zeros(FS // 2)
    y[: qtech.ENV_WIN] = 0.5
    note = st.Note(articulation="single", level_dbfs=-10, start=0, end=len(y))
    assert qtech.tail_dropout_ratio(y, [note]) == 0.0


def test_raw_metrics_keys_and_gain_dependence():
    outs = {k: np.tanh(2 * v.signal.astype(np.float64)) + 1e-4 for k, v in STIMS.items()}
    m0 = qtech.raw_metrics(outs, gain_db=0.0)
    m6 = qtech.raw_metrics(outs, gain_db=6.0)
    assert set(m0) == set(qtech.METRICS)
    # 레벨 지표만 이득을 따른다
    assert m6["dc_db"] - m0["dc_db"] == pytest.approx(6.0, abs=0.01)
    for k in ("asr_db", "ring_peak_db", "mono_violation_rate", "tail_dropout_ratio"):
        assert m6[k] == pytest.approx(m0[k], abs=1e-6)


def test_d_dyn_worse_with_tail_dropout():
    y, notes = _s3_out()
    g = y.copy()
    d = notes[-1]
    blk = FS // 100
    for k in range(0, 60, 3):
        a = d.start + 3 * FS + k * blk
        g[a : a + blk] = 0.0
    cal = {
        k: qtech.SigmoidParams(tau=0.0, s=2 * math.log(3) / qtech.IQR_FLOOR[k])
        for k in qtech.METRICS
    }
    base = _raw(tail_dropout_ratio=qtech.tail_dropout_ratio(y, notes))
    bad = _raw(tail_dropout_ratio=qtech.tail_dropout_ratio(g, notes))
    assert qtech.score(bad, cal).components["d_dyn"] < qtech.score(base, cal).components["d_dyn"]


# ---- 결함 검사 ----


def _clean(**over) -> dict[str, float]:
    """선이 있는 지표가 모두 선보다 1만큼 아래인 원시 지표."""
    return _raw(**{**{k: v - 1.0 for k, v in qtech.FAIL_LINE.items()}, **over})


def test_fail_line_constants_pinned():
    assert qtech.FAIL_LINE == {
        "asr_db": -23.668,
        "ring_peak_db": 5.965,
        "tail_dropout_ratio": 0.377,
    }


@pytest.mark.parametrize("metric", list(qtech.FAIL_LINE))
def test_defects_flags_a_metric_at_or_above_its_line(metric):
    line = qtech.FAIL_LINE[metric]
    assert qtech.defects(_clean(**{metric: float(np.nextafter(line, -np.inf))})) == ()
    assert qtech.defects(_clean(**{metric: line})) == (metric,)
    assert qtech.defects(_clean(**{metric: float(np.nextafter(line, np.inf))})) == (metric,)


def test_defects_lists_every_flagged_metric_in_metrics_order():
    raw = _clean(**dict(reversed(qtech.FAIL_LINE.items())))  # 넣는 순서는 결과와 상관없다
    assert qtech.defects(raw) == tuple(k for k in qtech.METRICS if k in qtech.FAIL_LINE)


def test_defects_ignores_metrics_without_a_line():
    no_line = [k for k in qtech.METRICS if k not in qtech.FAIL_LINE]
    assert no_line == ["silence_rms_dbfs", "dc_db", "mono_violation_rate"]
    assert qtech.defects(_clean(**dict.fromkeys(no_line, 1e9))) == ()


@pytest.mark.parametrize("metric", list(qtech.FAIL_LINE))
def test_defects_rejects_a_missing_or_non_finite_metric(metric):
    missing = {k: v for k, v in _clean().items() if k != metric}
    with pytest.raises(ValueError, match=metric):
        qtech.defects(missing)
    with pytest.raises(ValueError, match=metric):
        qtech.defects(_clean(**{metric: float("nan")}))  # NaN은 선과 비교하면 통과로 샌다
    with pytest.raises(ValueError):
        qtech.defects({})
