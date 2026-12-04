"""Gate 0 테스트: 측정, 층층이 판정, δ, 조정 격자 탐색, 이진 채점, 1회 소모 가드."""

import json

import numpy as np
import pytest
from scipy.signal import butter, fftconvolve, sosfilt

from nam_map import dsp, gate0
from nam_map import stimuli as st

FS = st.FS
S2 = st.build_stimuli()["s2"]

TH = gate0.Gate0Thresholds(theta_slope=-18.0, theta_cep=10.0, delta_slope=1.0, delta_cep=0.5)


def _burst(y: np.ndarray) -> np.ndarray:
    a, b = S2.segments["burst"]
    return y[a + st.RF : b]


# ---- 측정 ----


def test_measure_flat_vs_cab_like():
    x = S2.signal.astype(np.float64)
    flat = gate0.measure(_burst(np.tanh(2 * x)))
    sos = butter(4, 5000, fs=FS, output="sos")
    lp = gate0.measure(_burst(sosfilt(sos, np.tanh(2 * x))))
    assert abs(flat.slope_db_per_oct) < 2.0
    assert lp.slope_db_per_oct < -18.0
    assert gate0.signal_is_cab(lp, TH) is True
    assert gate0.signal_is_cab(flat, TH) is False


def test_signal_rule_either_condition():
    m = gate0.Gate0Measurement
    assert gate0.signal_is_cab(m(-20.0, 0.0), TH) is True
    assert gate0.signal_is_cab(m(0.0, 12.0), TH) is True
    assert gate0.signal_is_cab(m(-17.0, 9.0), TH) is False
    assert gate0.signal_is_cab(m(-18.0, 10.0), TH) is False  # 경계값은 엄격 부등호


# ---- 층층이 판정 ----


@pytest.mark.parametrize(
    ("label", "slope", "cep", "verdict"),
    [
        ("amp", -5.0, 2.0, "pass"),
        ("amp_cab", -30.0, 2.0, "cab"),
        ("amp_cab", -5.0, 20.0, "cab"),
        ("amp", -30.0, 2.0, "needs_review"),  # 라벨 amp, 신호 cab
        ("amp_cab", -5.0, 2.0, "needs_review"),  # 라벨 amp_cab, 신호 pass
        ("amp", -17.5, 2.0, "needs_review"),  # slope가 θ±δ 안
        ("amp", -5.0, 10.4, "needs_review"),  # cep가 θ±δ 안
        ("amp_cab", -18.9, 2.0, "needs_review"),  # cab 쪽 경계
        ("amp", -16.9, 9.4, "pass"),  # δ 바로 밖
    ],
)
def test_judge_layers(label, slope, cep, verdict):
    d = gate0.judge(label, gate0.Gate0Measurement(slope, cep), TH)
    assert d.verdict == verdict
    assert d.measurement == gate0.Gate0Measurement(slope, cep)


def test_judge_rejects_unknown_label():
    with pytest.raises(ValueError, match="pedal"):
        gate0.judge("pedal", gate0.Gate0Measurement(0.0, 0.0), TH)


def test_robust_delta():
    v = np.array([1.0, 2.0, 3.0, 4.0, 100.0])
    mad = np.median(np.abs(v - np.median(v)))
    assert gate0.robust_delta(v) == pytest.approx(1.4826 * mad * 0.5)
    assert gate0.robust_delta(np.full(7, 3.0)) == 0.0  # MAD 0 → 여유 폭 0
    with pytest.raises(ValueError, match="robust_delta: 비었거나 유한하지 않은 값"):
        gate0.robust_delta(np.array([]))


# ---- 조정 ----


def _m(pairs):
    return [gate0.Gate0Measurement(s, c) for s, c in pairs]


def test_calibrate_known_separable_case():
    neg = _m([(-float(i), 2.0 + 0.1 * i) for i in range(1, 11)])  # slope −1..−10
    pos_real = _m([(-30.0, 3.0), (-5.0, 15.0)])  # 두 번째는 켑스트럼으로만 잡힌다
    pos_synth = _m([(-25.0, 2.0), (-40.0, 1.0), (-2.0, 2.5)])  # 마지막은 잡을 수 없다
    cal = gate0.calibrate(neg, pos_real, pos_synth)
    assert cal.false_reject_rate == 0.0
    assert cal.detection_real == 1.0
    assert cal.detection_synth == pytest.approx(2 / 3)
    assert cal.n_negative == 10
    assert (cal.n_positive_real, cal.n_positive_synth) == (2, 3)
    th = cal.thresholds
    neg_flag = [gate0.signal_is_cab(m, th) for m in neg]
    assert neg_flag == [False] * 10
    # 동률이면 가장 덜 공격적인 임계값: θ_slope는 −10 아래 가장 낮은 후보, θ_cep는 가장 높은 후보
    assert th.theta_slope == pytest.approx((-25.0 + -10.0) / 2)
    assert th.theta_cep == pytest.approx((15.0 + 3.0) / 2)
    slopes = [m.slope_db_per_oct for m in neg]
    ceps = [m.cep_peak_db for m in neg]
    assert th.delta_slope == pytest.approx(gate0.robust_delta(np.array(slopes)))
    assert th.delta_cep == pytest.approx(gate0.robust_delta(np.array(ceps)))


def test_calibrate_respects_false_reject_budget():
    rng = np.random.default_rng(5)
    neg = _m(zip(rng.normal(-5, 3, 200), rng.normal(3, 1, 200), strict=True))
    pos = _m(zip(rng.normal(-12, 6, 300), rng.normal(5, 3, 300), strict=True))
    cal = gate0.calibrate(neg, pos[:100], pos[100:])
    flags = [gate0.signal_is_cab(m, cal.thresholds) for m in neg]
    assert cal.false_reject_rate == float(np.mean(flags))
    assert cal.false_reject_rate <= gate0.MAX_FALSE_REJECT == 0.025
    # 예산 2.5% = 200개 중 5개까지
    assert int(np.sum(flags)) <= 5
    det_all = np.mean([gate0.signal_is_cab(m, cal.thresholds) for m in pos])
    assert det_all == pytest.approx((cal.detection_real * 100 + cal.detection_synth * 200) / 300)


def test_calibrate_rejects_empty():
    with pytest.raises(ValueError, match="음성 또는 양성 측정값이 없다"):
        gate0.calibrate([], _m([(-30.0, 1.0)]), [])
    with pytest.raises(ValueError, match="음성 또는 양성 측정값이 없다"):
        gate0.calibrate(_m([(-1.0, 1.0)]), [], [])


# ---- 합성 캐비넷 응답 + 신호 수준 조정 ----


def test_synth_cab_responses():
    irs = gate0.synth_cab_responses()
    assert len(irs) == gate0.N_SYNTH_CAB == 24
    again = gate0.synth_cab_responses()
    for a, b in zip(irs, again, strict=True):
        np.testing.assert_array_equal(a, b)
    assert all(dsp.is_cab_ir(h) for h in irs)
    assert len({h.tobytes() for h in irs}) == 24


def _amps():
    lp = butter(2, 9000, fs=FS, output="sos")
    return [
        lambda x: np.tanh(1.5 * x),
        lambda x: np.tanh(4 * x),
        lambda x: np.tanh(12 * x + 0.3),
        lambda x: sosfilt(lp, np.tanh(6 * x)),
        lambda x: np.clip(5 * x, -0.8, 1.0),
        lambda x: x + 0.2 * x**2,
    ]


def test_calibrate_on_synthetic_signals_meets_false_reject_budget():
    x = S2.signal.astype(np.float64)
    outs = [f(x) for f in _amps()]
    neg = [gate0.measure(_burst(y)) for y in outs]
    cabs = gate0.synth_cab_responses()
    pos = [gate0.measure(_burst(fftconvolve(y, h)[: len(y)])) for y in outs for h in cabs[:8]]
    cal = gate0.calibrate(neg, pos[:8], pos[8:])
    assert cal.false_reject_rate <= 0.025
    assert cal.detection_synth >= 0.9
    assert [gate0.signal_is_cab(m, cal.thresholds) for m in neg] == [False] * len(neg)


# ---- 이진 채점(임계값 하나, 확인 필요 범위 없음) ----


def test_score_binary_single_threshold():
    amp = _m([(-5.0, 2.0), (-17.9, 2.0), (-19.0, 2.0), (-1.0, 11.0)])
    cab = _m([(-30.0, 2.0), (-10.0, 2.0)] * (gate0.MIN_AMP_CAB // 2))  # 최소 표본에서 채점된다
    r = gate0.score(amp, cab, TH)
    assert r == {
        "false_reject_rate": 2 / 4,
        "detection_rate": 1 / 2,
        "n_amp": 4,
        "n_amp_cab": gate0.MIN_AMP_CAB,
    }


@pytest.mark.parametrize(
    ("n_amp", "n_cab", "message"),
    [
        (0, gate0.MIN_AMP_CAB, "앰프 전용 채점 세트가 비었다"),
        (1, 0, f"amp_cab 양성 0개 < {gate0.MIN_AMP_CAB}"),
        (1, gate0.MIN_AMP_CAB - 1, f"amp_cab 양성 {gate0.MIN_AMP_CAB - 1}개 < {gate0.MIN_AMP_CAB}"),
    ],
)
def test_score_refuses_a_set_too_small_to_score(n_amp, n_cab, message):
    # 검출률 합격선 98%에서 놓침 1개를 허용하는 최소 표본이 50개다(1/50 = 2%)
    assert gate0.MIN_AMP_CAB == 50
    with pytest.raises(ValueError, match=message):
        gate0.score(_m([(-5.0, 2.0)] * n_amp), _m([(-30.0, 2.0)] * n_cab), TH)


# ---- 1회 소모 가드 ----


def test_fingerprint_canonical():
    assert gate0.fingerprint({"b": 1, "a": [1.0, 2]}) == gate0.fingerprint({"a": [1.0, 2], "b": 1})
    assert gate0.fingerprint({"a": 1}) != gate0.fingerprint({"a": 2})
    assert len(gate0.fingerprint({})) == 64


def test_score_once_records_and_guards(tmp_path):
    path = tmp_path / "consumed.json"
    calls = []

    def compute():
        calls.append(1)
        return {"false_reject_rate": 0.0, "n_amp": 3}

    r1 = gate0.score_once(path, "set-A", "thr-1", compute, ["p2", "p1"])
    assert r1 == {"false_reject_rate": 0.0, "n_amp": 3}
    expected = {
        "records": [
            {
                "scoring_set_fingerprint": "set-A",
                "threshold_fingerprint": "thr-1",
                "profile_ids": ["p1", "p2"],
                "results": {"false_reject_rate": 0.0, "n_amp": 3},
            }
        ]
    }
    assert json.loads(path.read_text()) == expected
    # 같은 지문 → 다시 계산하지 않고 기록을 돌려준다
    assert gate0.score_once(path, "set-A", "thr-1", compute, ["p1", "p2"]) == r1
    assert len(calls) == 1
    # 같은 세트, 다른 임계값 → 에러, 파일 그대로
    with pytest.raises(gate0.ScoringSetConsumed):
        gate0.score_once(path, "set-A", "thr-2", compute, ["p1", "p2"])
    # 구성을 바꾼 세트라도 소모된 프로파일과 겹치면 다른 임계값으로는 채점 불가
    with pytest.raises(gate0.ScoringSetConsumed, match="겹치는"):
        gate0.score_once(path, "set-B", "thr-2", compute, ["p2", "p3"])
    assert json.loads(path.read_text()) == expected
    assert len(calls) == 1
    # 겹치지 않는 세트는 새 임계값으로 채점된다
    gate0.score_once(path, "set-C", "thr-2", compute, ["p9"])
    assert len(calls) == 2


def test_read_scoring_only_from_record(tmp_path):
    path = tmp_path / "consumed.json"
    assert gate0.read_scoring(path, "set-A", "thr-1") == {"status": "not_scored"}
    gate0.score_once(path, "set-A", "thr-1", lambda: {"detection_rate": 0.5}, ["p1"])
    assert gate0.read_scoring(path, "set-A", "thr-1") == {
        "status": "scored",
        "results": {"detection_rate": 0.5},
    }
    assert gate0.read_scoring(path, "set-A", "thr-2") == {
        "status": "consumed",
        "threshold_fingerprint": "thr-1",
    }
