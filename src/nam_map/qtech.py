"""Q_tech: 원시 지표(ASR·R_ring·D_dyn), 시그모이드 조정, 가중 기하평균 (계획 3.4).

모든 지표는 낮을수록 좋다. σ_k(x) = 1/(1+exp(s_k(x−τ_k))), τ_k = 조정 분포 중앙값,
s_k = 2·ln3 / max(IQR, IQR_FLOOR[k]). 사분위가 대칭이면 σ(p25)=0.75, σ(p75)=0.25가 정확히
성립하고, 비대칭이면 두 점의 σ 차이가 0.5에 가깝게 유지된다(τ=중앙값을 지키는 쪽을 택함).
조합은 로그 영역에서 한다 — σ가 float64에서 1.0으로 포화돼도 결함 회귀의 엄격 부등호가 산다.
"""

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.special import expit, log_expit

from nam_map import dsp
from nam_map import stimuli as st

FS = st.FS
METRICS = (
    "asr_db",
    "ring_peak_db",
    "silence_rms_dbfs",
    "dc_db",
    "mono_violation_rate",
    "tail_dropout_ratio",
)
COMPONENTS = {
    "asr": ("asr_db",),
    "r_ring": ("ring_peak_db", "silence_rms_dbfs", "dc_db"),
    "d_dyn": ("mono_violation_rate", "tail_dropout_ratio"),
}
WEIGHTS = {"asr": 0.35 / 0.85, "r_ring": 0.25 / 0.85, "d_dyn": 0.25 / 0.85}  # U5: E_meta 제외

# IQR 바닥: 조정 분포가 한 값에 몰리면(위반율·끊김 비율은 대부분 0) IQR=0이라 s가 무한대가 된다.
# 각 바닥은 "의미 있는 최소 변화" 폭이다. 분포가 퇴화하면 τ에서 바닥만큼 나빠질 때 σ=0.5→0.1.
#   asr_db·ring_peak_db 1 dB: 스펙트럼 추정 흔들림 수준
#   silence_rms_dbfs·dc_db 3 dB: 레벨 지표의 체감 최소 차
#   mono_violation_rate 1/42: S3 단계 비교 42개 중 위반 1개
#   tail_dropout_ratio 0.01: 꼬리 에너지의 1%
IQR_FLOOR = {
    "asr_db": 1.0,
    "ring_peak_db": 1.0,
    "silence_rms_dbfs": 3.0,
    "dc_db": 3.0,
    "mono_violation_rate": 1 / (len(st.S3_ARTICULATIONS) * (len(st.S3_LEVELS_DBFS) - 1)),
    "tail_dropout_ratio": 0.01,
}

# 결함 검사 선: 고정된 가장 강한 결함 주입(alias_2·ring_2·gate_2)이 채점용 절반의 캡처 29개에 낸
# 지표값의 최솟값(2026-11-29 실측, 소수 셋째 자리에서 내림 — 올리면 그 캡처가 선 아래로 빠진다).
# 그 29개에서는 가장 강한 주입이 100% 걸리고 원본은 0개 걸린다(선을 정한 표본이라 당연하다).
# 선을 정하지 않은 조정용 절반 217개에서는 가장 강한 주입의 97.7%·93.5%·99.1%
# (에일리어싱·링잉·끊김)가 걸리고 원본은 4개 걸린다. 합격선은 정해지지 않았다(사용자 확인 필요).
# silence_rms_dbfs·dc_db·mono_violation_rate는 대응하는 결함 주입이 없어 선을 두지 않는다.
FAIL_LINE = {"asr_db": -23.668, "ring_peak_db": 5.965, "tail_dropout_ratio": 0.377}

ASR_FLOOR_DB = -150.0  # float 연산 잔차 아래 바닥
LEVEL_FLOOR = 1e-7  # −140 dBFS, 24-bit 바닥 아래. RMS·DC·포락선 dB 바닥
RING_BAND_HZ = (8000.0, 12000.0)
SILENCE_GUARD = FS // 10  # 무음 구간 양끝 100 ms는 버린다(리샘플 필터 프리링 등)
ENV_WIN = FS // 200  # 5 ms 포락선 창
ENV_HOP = FS // 400  # 2.5 ms
DROP_DB = 20.0
DROP_LOOK = 4  # 10 ms = 4 hop
TAIL_DB = 30.0


@dataclass(frozen=True)
class SigmoidParams:
    tau: float
    s: float


@dataclass(frozen=True)
class QtechScore:
    q: float
    log_q: float
    components: dict[str, float]
    sigmas: dict[str, float]


Calibration = dict[str, SigmoidParams]


# ---- 시그모이드 ----


def sigmoid(x: float, p: SigmoidParams) -> float:
    return float(expit(-p.s * (x - p.tau)))


def log_sigmoid(x: float, p: SigmoidParams) -> float:
    return float(log_expit(-p.s * (x - p.tau)))


def fit_sigmoid(values: Sequence[float] | np.ndarray, iqr_floor: float) -> SigmoidParams:
    v = np.asarray(values, dtype=np.float64)
    if v.size == 0 or not np.all(np.isfinite(v)):
        raise ValueError("fit_sigmoid: 비었거나 유한하지 않은 값")
    p25, p75 = np.percentile(v, [25, 75])
    return SigmoidParams(float(np.median(v)), 2 * math.log(3) / max(float(p75 - p25), iqr_floor))


def calibrate(rows: Sequence[Mapping[str, float]]) -> Calibration:
    """조정용 원시 지표 행들 → 지표별 (τ, s)."""
    if len(rows) == 0:
        raise ValueError("calibrate: 조정용 측정값이 없다")
    for k in METRICS:
        if any(k not in r for r in rows):
            raise ValueError(f"calibrate: 지표 {k} 누락")
    return {k: fit_sigmoid([r[k] for r in rows], IQR_FLOOR[k]) for k in METRICS}


def save_calibration(cal: Calibration, path: Path) -> None:
    Path(path).write_text(json.dumps({k: asdict(cal[k]) for k in METRICS}, indent=2))


def load_calibration(path: Path) -> Calibration:
    data = json.loads(Path(path).read_text())
    if set(data) != set(METRICS):
        raise ValueError(f"{path}: 지표 집합 불일치 {sorted(data)}")
    cal = {k: SigmoidParams(float(data[k]["tau"]), float(data[k]["s"])) for k in METRICS}
    for k, p in cal.items():
        if not (math.isfinite(p.tau) and math.isfinite(p.s) and p.s > 0):
            raise ValueError(f"{path}: {k} 매개변수가 잘못됐다 {p}")
    return cal


def score(raw: Mapping[str, float], cal: Calibration) -> QtechScore:
    """Q_tech = 100·∏ C_c^{w_c}, C_c = 하위 σ들의 기하평균."""
    logs = {k: log_sigmoid(raw[k], cal[k]) for k in METRICS}
    comp_log = {c: float(np.mean([logs[k] for k in ks])) for c, ks in COMPONENTS.items()}
    log_unit = sum(WEIGHTS[c] * comp_log[c] for c in COMPONENTS)
    log_q = math.log(100) + log_unit
    return QtechScore(
        q=100 * math.exp(log_unit),
        log_q=log_q,
        components={c: math.exp(v) for c, v in comp_log.items()},
        sigmas={k: math.exp(v) for k, v in logs.items()},
    )


def defects(raw: Mapping[str, float]) -> tuple[str, ...]:
    """원시 지표가 결함 검사 선 이상인 지표 이름(METRICS 순서). 빈 튜플이면 통과."""
    for k in FAIL_LINE:
        if k not in raw or not math.isfinite(raw[k]):
            raise ValueError(f"defects: 지표 {k}가 없거나 유한하지 않다")
    return tuple(k for k in METRICS if k in FAIL_LINE and raw[k] >= FAIL_LINE[k])


# ---- 원시 지표 ----


def asr_db(window: np.ndarray, f0: int) -> float:
    """정확히 1 s 창(1 Hz 빈)에서 10·log10(E_비배음 / E_배음).

    DC 빈은 뺀다(R_ring에서 따로 잰다).
    """
    x = dsp.check_signal(window, "asr window")
    if len(x) != FS:
        raise ValueError(f"asr_db: 창 길이 {len(x)} ≠ {FS}")
    if not np.any(x):
        raise ValueError("asr_db: 무음 입력")
    p = np.abs(np.fft.rfft(x)) ** 2
    harm = np.zeros(len(p), dtype=bool)
    harm[np.arange(f0, FS // 2, f0)] = True
    other = ~harm
    other[0] = False
    e_h = p[harm].sum()
    e_a = p[other].sum()  # 빼기로 구하면 E_a/E_h ≈ 1e-14 근처에서 상쇄 오차가 난다
    if e_h <= 0:
        raise ValueError("asr_db: 배음 에너지 0")
    return float(10 * np.log10(e_a / e_h + 10 ** (ASR_FLOOR_DB / 10)))


def ring_peak_db(burst: np.ndarray) -> float:
    """8~12 kHz Welch 스펙트럼(dB)에서 log-주파수 1차 추세를 뺀 잔차의 최댓값 − 중앙값."""
    f, p = dsp.welch_psd(burst, "ring burst")
    m = (f >= RING_BAND_HZ[0]) & (f <= RING_BAND_HZ[1])
    db = 10 * np.log10(p[m] + 1e-30)
    lf = np.log2(f[m])
    r = db - np.polyval(np.polyfit(lf, db, 1), lf)
    return float(r.max() - np.median(r))


def silence_rms_dbfs(y: np.ndarray) -> float:
    y = dsp.check_signal(y, "silence")
    return float(20 * np.log10(np.sqrt(np.mean(y**2)) + LEVEL_FLOOR))


def dc_db(y: np.ndarray) -> float:
    y = dsp.check_signal(y, "dc")
    return float(20 * np.log10(abs(np.mean(y)) + LEVEL_FLOOR))


def mono_violation_rate(rms_db: np.ndarray) -> float:
    """(주법, 레벨 오름차순) 출력 RMS dB 행렬에서 단계별 감소(Δ<0) 비율."""
    d = np.diff(np.asarray(rms_db, dtype=np.float64), axis=1)
    return float(np.mean(d < 0))


def _env_db(y: np.ndarray) -> np.ndarray:
    """5 ms 창, 2.5 ms 홉 RMS 포락선(dB). 프레임 i는 [i·HOP, i·HOP+WIN)."""
    ms = sliding_window_view(y**2, ENV_WIN)[::ENV_HOP].mean(axis=1)
    return 20 * np.log10(np.sqrt(ms) + LEVEL_FLOOR)


def tail_dropout_ratio(y: np.ndarray, notes: Sequence[st.Note]) -> float:
    """감쇠 꼬리 포락선 끊김 에너지 비율.

    음마다 꼬리 = 피크 뒤 포락선 < (그 음 피크 − 30 dB)인 프레임. 끊김 = 꼬리 프레임이
    직전 10 ms 최대보다 20 dB 이상 떨어지고, 같은 음 안에서 다시 10 ms 안에 20 dB 이상
    올라오는(회복) 구간. 끊김 에너지는 떨어지기 직전 레벨이 끊김 동안 이어졌다고 본 값이다.
    비율 = 끊김 에너지 / (꼬리 에너지 + 끊김 에너지). 꼬리가 없으면 끊김도 없으므로 0.
    """
    y = dsp.check_signal(y, "s3 output")
    e = _env_db(y)
    tail_e = drop_e = 0.0
    for n in notes:
        i0 = -(-n.start // ENV_HOP)
        i1 = min((n.end - ENV_WIN) // ENV_HOP + 1, len(e))
        en = e[i0:i1]
        if len(en) <= DROP_LOOK:
            continue
        pk = int(np.argmax(en))
        thr = en[pk] - TAIL_DB
        tail = np.zeros(len(en), dtype=bool)
        tail[pk + 1 :] = en[pk + 1 :] < thr
        tail_e += float(np.sum(10 ** (en[tail] / 10)))
        # 직전 10 ms 이력이 없는 앞 프레임은 떨어짐·회복으로 세지 않는다
        prev_max = np.full(len(en), -np.inf)
        prev_min = np.full(len(en), np.inf)
        win = sliding_window_view(en, DROP_LOOK)[:-1]
        prev_max[DROP_LOOK:] = win.max(axis=1)
        prev_min[DROP_LOOK:] = win.min(axis=1)
        falls = tail & (en <= prev_max - DROP_DB)
        rises = en >= prev_min + DROP_DB
        k = pk + 1
        while k < len(en):
            if falls[k]:
                up = np.flatnonzero(rises[k + 1 :])
                if up.size == 0:
                    break  # 음 끝까지 회복 없음 → 끊김 아님(자연 종료)
                j = k + 1 + int(up[0])
                drop_e += (j - k) * 10 ** (prev_max[k] / 10)
                k = j
            k += 1
    total = tail_e + drop_e
    return drop_e / total if total > 0 else 0.0


def _check_outputs(outputs: Mapping[str, np.ndarray], names: Sequence[str]) -> None:
    stims = st.build_stimuli()
    for name in names:
        if name not in outputs:
            raise ValueError(f"출력 누락: {name}")
        if len(outputs[name]) != len(stims[name].signal):
            raise ValueError(f"{name}: 출력 길이 {len(outputs[name])} ≠ 입력 길이")


QTECH_STIMULI = tuple(f"s1_{f}" for f in st.S1_FREQS_HZ) + ("s2", "s3")


def raw_metrics(outputs: Mapping[str, np.ndarray], gain_db: float) -> dict[str, float]:
    """원출력에 라우드니스 이득을 곱한 뒤 원시 지표 6개를 잰다(대역 가중 없음)."""
    _check_outputs(outputs, QTECH_STIMULI)
    if not math.isfinite(gain_db):
        raise ValueError(f"gain_db가 유한하지 않다: {gain_db}")
    stims = st.build_stimuli()
    g = 10 ** (gain_db / 20)
    y = {k: dsp.check_signal(outputs[k], k) * g for k in QTECH_STIMULI}
    asr = []
    for f0 in st.S1_FREQS_HZ:
        a, b = stims[f"s1_{f0}"].segments["analysis"]
        asr.append(asr_db(y[f"s1_{f0}"][a:b], f0))
    seg = stims["s2"].segments
    ba, bb = seg["burst"]
    sa, sb = seg["silence"]
    silence = y["s2"][sa + SILENCE_GUARD : sb - SILENCE_GUARD]
    notes = stims["s3"].notes
    rms = np.array(
        [
            [
                20 * np.log10(np.sqrt(np.mean(y["s3"][n.start : n.end] ** 2)) + LEVEL_FLOOR)
                for n in notes
                if n.articulation == art
            ]
            for art in st.S3_ARTICULATIONS
        ]
    )
    return {
        "asr_db": float(np.mean(asr)),
        "ring_peak_db": ring_peak_db(y["s2"][ba + st.RF : bb]),
        "silence_rms_dbfs": silence_rms_dbfs(silence),
        "dc_db": dc_db(silence),
        "mono_violation_rate": mono_violation_rate(rms),
        "tail_dropout_ratio": tail_dropout_ratio(y["s3"], notes),
    }
