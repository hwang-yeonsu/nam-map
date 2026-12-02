"""톤 특징(계획 3.6): 고차원 96D와 기준선 72D. 모든 값은 dB 또는 log(또는 그 기울기)다.

입력은 `measure.run_stimuli` 출력과 라우드니스 이득(dB). 이득은 Q_tech와 같이 원출력에 곱한다
(3.4) — 녹음 볼륨 차이가 S_lin 32차원을 통째로 밀어 ±4.5 dB EQ로 못 메우는 거리를 만들지
않게 하려는 것이다. 배음비·스펙트럼 비율 특징은 이득과 무관하다.

고차원 96D = S_harm 36 ⊕ S_dyn 16 ⊕ S_touch 12 ⊕ S_lin 32 (설계서 §4.2 잠정안)
  S_harm  feat_sine 4레벨(−30/−20/−10/−3 dBFS) × H2~H10, dB re H1(1 s 창, 1 Hz 빈)
  S_dyn   S3, 4대역(DYN_BANDS_HZ) × 4:
          attack_crest_db         single·chord(≥ −24 dBFS) 첫 15 ms 파고율(dB) 출력 − 입력, 평균
          palm_decay_log10tau     palm(≥ −24 dBFS) 대역 포락선 감쇠 시정수 log10(s), 평균
          sag_recovery_log10tau   chord(≥ −12 dBFS) 대역 이득(출력−입력 포락선 dB)이 최저점에서
                                  63.2% 회복하는 시간 log10(s), 평균
          compression_curvature   single·chord −39~0 dBFS 대역 RMS dB를 입력 레벨에 2차 회귀한 곡률
                                  (dB/dB²), 평균
  S_touch S3, 주법 3(single/chord/palm) × 4. S3는 레벨마다 같은 파형을 스케일만 바꿔 쓰므로
          선형계라면 (출력/입력 진폭)이 모든 레벨에서 같다. THD+N 대용 = 기준 음(−39 dBFS) 대비
          정규화 출력의 차이 에너지 비(dB, 바닥 −120). −36~0 dBFS 13레벨에서:
          distortion_slope        THD+N 대용의 레벨 1차 기울기(dB/dB)
          centroid_shift          log2(출력 스펙트럴 중심, 50 Hz~12 kHz)의 레벨 기울기(oct/dB)
          cleanup_residual_db     THD+N 대용 1차 회귀의 잔차 RMS(dB) — 클린업 선형성
          breakup_dbfs            THD+N 대용이 −20 dB를 처음 넘는 입력 레벨(dBFS).
                                  끝까지 안 넘으면 NO_BREAKUP_DBFS
  각 주법의 첫 음(−42 dBFS)은 앞 주법 0 dBFS 음의 꼬리가 모델·대역 필터 기억으로 섞이므로
  레벨 회귀(곡률·S_touch)에서 뺀다. 그다음 음부터는 앞 음이 늘 3 dB 아래 같은 파형이라 선형계에서
  비율이 정확히 같다.
  S_lin   −12 dBFS 잡음의 ERB 32밴드 전달함수(출력 dB − 입력 dB)
기준선 72D = −20·−6 dBFS 잡음 ERB 32밴드 전달함수(64) ⊕ −20·−3 dBFS 사인 H2~H5(8)

log 전에 모두 ε 바닥을 둔다(배음·밴드 전력이 수치 0이어도 유한값). 무음 출력은 H1·대역 전력을
정의할 수 없으므로 ValueError다.
"""

from collections.abc import Mapping

import numpy as np
from scipy.signal import butter, sosfilt

from nam_map import dsp, qtech
from nam_map import stimuli as st

FS = st.FS
HARM_ORDERS = tuple(range(2, 11))
HARM_FLOOR_DB = -120.0  # float32 잡음 위: 깨끗한 앰프는 상수(바닥)로 모인다
LIN_FLOOR_DB = -120.0
LIN_NOISE_DBFS = -12
BASELINE_NOISE_DBFS = (-20, -6)
BASELINE_SINE_DBFS = (-20, -3)
BASELINE_HARM_ORDERS = (2, 3, 4, 5)

DYN_BANDS_HZ = ((60, 250), (250, 1000), (1000, 4000), (4000, 12000))
DYN_MIN_LEVEL_DBFS = -24
SAG_MIN_LEVEL_DBFS = -12
ATTACK_LEN = int(0.015 * FS)
ENV_HOP_S = qtech.ENV_HOP / FS
DECAY_SPAN_DB = 30.0
SAG_SEARCH_FRAMES = round(0.1 / ENV_HOP_S)  # 최저점은 피크 뒤 100 ms 안에서 찾는다
SAG_TAIL_FRAMES = 10
SAG_MIN_DB = 0.5  # 이보다 얕은 처짐은 회복할 것이 없다 → TAU 하한
TAU_RANGE_S = (1e-3, 10.0)
FIRST_CLEAN_LEVEL_DBFS = st.S3_LEVELS_DBFS[1]  # −39: 레벨 회귀 시작·S_touch 기준 음
CENTROID_BAND_HZ = dsp.ERB_RANGE_HZ
BREAKUP_THD_DB = -20.0
NO_BREAKUP_DBFS = 3.0  # 최대 입력(0 dBFS) + 3: 브레이크업 없음
RATIO_FLOOR = 1e-12
_EPS = qtech.LEVEL_FLOOR

_DYN_QTY = (
    "attack_crest_db",
    "palm_decay_log10tau",
    "sag_recovery_log10tau",
    "compression_curvature",
)
_TOUCH_QTY = ("distortion_slope", "centroid_shift", "cleanup_residual_db", "breakup_dbfs")

NAMES: tuple[str, ...] = (
    tuple(f"harm_{lv}dB_h{k}" for lv in st.FEATURE_SINE_LEVELS_DBFS for k in HARM_ORDERS)
    + tuple(f"dyn_{lo}-{hi}Hz_{q}" for lo, hi in DYN_BANDS_HZ for q in _DYN_QTY)
    + tuple(f"touch_{a}_{q}" for a in st.S3_ARTICULATIONS for q in _TOUCH_QTY)
    + tuple(f"lin_erb{i:02d}" for i in range(dsp.N_ERB))
)
BLOCKS = {
    "harm": slice(0, 36),
    "dyn": slice(36, 52),
    "touch": slice(52, 64),
    "lin": slice(64, 96),
}
BASELINE_NAMES: tuple[str, ...] = tuple(
    f"base_erb_{lv}dB_{i:02d}" for lv in BASELINE_NOISE_DBFS for i in range(dsp.N_ERB)
) + tuple(f"base_harm_{lv}dB_h{k}" for lv in BASELINE_SINE_DBFS for k in BASELINE_HARM_ORDERS)
BASELINE_BLOCKS = {"erb": slice(0, 64), "harm": slice(64, 72)}

FEATURE_STIMULI = (
    tuple(f"feat_sine_{lv}" for lv in st.FEATURE_SINE_LEVELS_DBFS)
    + tuple(f"feat_noise_{lv}" for lv in st.FEATURE_NOISE_LEVELS_DBFS)
    + ("s3",)
)


# ---- 원시 측정 ----


def harmonics_db(window: np.ndarray, f0: int) -> np.ndarray:
    """1 s 창(1 Hz 빈)에서 H2~H10 전력 dB re H1. 바닥 HARM_FLOOR_DB."""
    x = dsp.check_signal(window, "harmonics window")
    if len(x) != FS:
        raise ValueError(f"harmonics_db: 창 길이 {len(x)} ≠ {FS}")
    p = np.abs(np.fft.rfft(x)) ** 2
    if p[f0] <= 0:
        raise ValueError("harmonics_db: H1 전력 0 — 배음비를 정의할 수 없다")
    ratio = p[[k * f0 for k in HARM_ORDERS]] / p[f0]
    return 10 * np.log10(ratio + 10 ** (HARM_FLOOR_DB / 10))


def erb_transfer_db(y: np.ndarray, x: np.ndarray) -> np.ndarray:
    """ERB 32밴드 전달함수 dB = 출력 밴드 전력 / 입력 밴드 전력. 바닥 LIN_FLOOR_DB."""
    y = dsp.check_signal(y, "erb output")
    x = dsp.check_signal(x, "erb input")
    if not np.any(y):
        raise ValueError("erb_transfer_db: 무음 출력")
    px = dsp._erb_band_power(x, None)
    if not np.all(px > 0):
        raise ValueError("erb_transfer_db: 입력 밴드 전력 0")
    return 10 * np.log10(dsp._erb_band_power(y, None) / px + 10 ** (LIN_FLOOR_DB / 10))


def _clamped_log10_tau(tau: float) -> float:
    return float(np.log10(np.clip(tau, *TAU_RANGE_S)))


def decay_log10_tau(env_db: np.ndarray) -> float:
    """포락선 dB의 피크부터 (피크 − 30 dB) 아래로 떨어지기 전까지 1차 회귀 → 진폭 시정수.

    2 프레임 미만이면 즉시 떨어진 것(하한), 감쇠하지 않으면 상한.
    """
    e = np.asarray(env_db, dtype=np.float64)
    pk = int(np.argmax(e))
    seg = e[pk:]
    below = np.flatnonzero(seg < seg[0] - DECAY_SPAN_DB)
    seg = seg[: below[0]] if below.size else seg
    if len(seg) < 2:
        return _clamped_log10_tau(0.0)
    slope = np.polyfit(np.arange(len(seg)) * ENV_HOP_S, seg, 1)[0]  # dB/s
    return _clamped_log10_tau(20 / np.log(10) / -slope if slope < 0 else np.inf)


def recovery_log10_tau(g_db: np.ndarray) -> float:
    """이득 곡선(dB)이 처음 100 ms 안 최저점에서 끝값 쪽으로 63.2% 회복하는 시간."""
    g = np.asarray(g_db, dtype=np.float64)
    i0 = int(np.argmin(g[:SAG_SEARCH_FRAMES]))
    depth = float(np.median(g[-SAG_TAIL_FRAMES:])) - g[i0]
    if depth < SAG_MIN_DB:
        return _clamped_log10_tau(0.0)
    up = np.flatnonzero(g[i0:] >= g[i0] + (1 - np.exp(-1)) * depth)
    return _clamped_log10_tau(up[0] * ENV_HOP_S if up.size else np.inf)


def _crest_db(seg: np.ndarray) -> float:
    return float(20 * np.log10((np.max(np.abs(seg)) + _EPS) / (np.sqrt(np.mean(seg**2)) + _EPS)))


def _rms_db(seg: np.ndarray) -> float:
    return float(20 * np.log10(np.sqrt(np.mean(seg**2)) + _EPS))


def _band_dyn(y: np.ndarray, x: np.ndarray, notes: tuple[st.Note, ...]) -> list[float]:
    """한 대역에서 S_dyn 4개(_DYN_QTY 순서)."""

    def pick(arts, min_level=-np.inf):
        return [n for n in notes if n.articulation in arts and n.level_dbfs >= min_level]

    attack = [
        _crest_db(y[n.start : n.start + ATTACK_LEN]) - _crest_db(x[n.start : n.start + ATTACK_LEN])
        for n in pick(("single", "chord"), DYN_MIN_LEVEL_DBFS)
    ]
    palm = [
        decay_log10_tau(qtech._env_db(y[n.start : n.end]))
        for n in pick(("palm",), DYN_MIN_LEVEL_DBFS)
    ]
    sag = []
    for n in pick(("chord",), SAG_MIN_LEVEL_DBFS):
        ey, ex = qtech._env_db(y[n.start : n.end]), qtech._env_db(x[n.start : n.end])
        pk = int(np.argmax(ex))
        valid = np.flatnonzero(ex[pk:] < ex[pk] - DECAY_SPAN_DB)
        end = pk + (valid[0] if valid.size else len(ex) - pk)
        sag.append(recovery_log10_tau(ey[pk:end] - ex[pk:end]))
    curv = []
    for art in ("single", "chord"):
        ns = pick((art,), FIRST_CLEAN_LEVEL_DBFS)
        lv = [n.level_dbfs for n in ns]
        curv.append(np.polyfit(lv, [_rms_db(y[n.start : n.end]) for n in ns], 2)[0])
    return [float(np.mean(v)) for v in (attack, palm, sag, curv)]


def _touch(y: np.ndarray, notes: tuple[st.Note, ...], art: str) -> list[float]:
    """한 주법에서 S_touch 4개(_TOUCH_QTY 순서)."""
    ns = [n for n in notes if n.articulation == art and n.level_dbfs >= FIRST_CLEAN_LEVEL_DBFS]
    ref = ns[0]
    yr = y[ref.start : ref.end] / 10 ** (ref.level_dbfs / 20)
    lv = np.array([n.level_dbfs for n in ns[1:]], dtype=np.float64)
    f = np.fft.rfftfreq(len(yr), 1 / FS)
    m = (f >= CENTROID_BAND_HZ[0]) & (f <= CENTROID_BAND_HZ[1])
    thd, cen = [], []
    for n in ns[1:]:
        yn = y[n.start : n.end] / 10 ** (n.level_dbfs / 20)
        thd.append(
            10 * np.log10(np.sum((yn - yr) ** 2) / max(np.sum(yn**2), _EPS**2) + RATIO_FLOOR)
        )
        p = np.abs(np.fft.rfft(yn)) ** 2
        cen.append(np.log2(max(np.sum(f[m] * p[m]) / max(np.sum(p[m]), _EPS**2), f[m][0])))
    thd_db = np.array(thd)
    coef = np.polyfit(lv, thd_db, 1)
    resid = thd_db - np.polyval(coef, lv)
    hit = np.flatnonzero(thd_db > BREAKUP_THD_DB)
    return [
        float(coef[0]),
        float(np.polyfit(lv, cen, 1)[0]),
        float(np.sqrt(np.mean(resid**2))),
        float(lv[hit[0]]) if hit.size else NO_BREAKUP_DBFS,
    ]


# ---- 조립 ----


def extract(outputs: Mapping[str, np.ndarray], gain_db: float) -> dict[str, list[float]]:
    """출력 사전 → {"high_dim": 96, "baseline": 72}(JSON 그대로 저장 가능한 float 목록)."""
    qtech._check_outputs(outputs, FEATURE_STIMULI)
    if not np.isfinite(gain_db):
        raise ValueError(f"gain_db가 유한하지 않다: {gain_db}")
    stims = st.build_stimuli()
    g = 10 ** (gain_db / 20)
    y = {k: dsp.check_signal(outputs[k], k) * g for k in FEATURE_STIMULI}

    def window(name):
        a, b = stims[name].segments["analysis"]
        return y[name][a:b], dsp.check_signal(stims[name].signal[a:b], name)

    harm = {
        lv: harmonics_db(window(f"feat_sine_{lv}")[0], st.FEATURE_SINE_HZ)
        for lv in st.FEATURE_SINE_LEVELS_DBFS
    }
    lin = {lv: erb_transfer_db(*window(f"feat_noise_{lv}")) for lv in st.FEATURE_NOISE_LEVELS_DBFS}

    y3, x3 = y["s3"], dsp.check_signal(stims["s3"].signal, "s3")
    notes = stims["s3"].notes
    dyn = []
    for lo, hi in DYN_BANDS_HZ:
        sos = butter(4, (lo, hi), "bandpass", fs=FS, output="sos")
        dyn += _band_dyn(sosfilt(sos, y3), sosfilt(sos, x3), notes)
    touch = [v for art in st.S3_ARTICULATIONS for v in _touch(y3, notes, art)]

    high = np.concatenate(
        [
            np.concatenate([harm[lv] for lv in st.FEATURE_SINE_LEVELS_DBFS]),
            dyn,
            touch,
            lin[LIN_NOISE_DBFS],
        ]
    )
    base = np.concatenate(
        [lin[lv] for lv in BASELINE_NOISE_DBFS]
        + [harm[lv][[k - 2 for k in BASELINE_HARM_ORDERS]] for lv in BASELINE_SINE_DBFS]
    )
    if not (np.all(np.isfinite(high)) and np.all(np.isfinite(base))):
        raise ValueError("features: 유한하지 않은 특징값")  # 바닥·클램프가 깨졌다는 뜻
    return {"high_dim": high.tolist(), "baseline": base.tolist()}
