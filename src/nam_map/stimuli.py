"""측정용 자극 합성 (S1·S2·S3, 특징용 자극).

모든 자극은 48 kHz float32이고 시드 고정 결정적 합성이다. 분석 구간은 `segments`·`notes`로
노출한다. 정현파 자극은 수용장(RF) 프리롤 뒤 정확히 1 s(48000 샘플) 창을 분석해 빈 간격이
1 Hz다. 주파수는 정수 Hz 소수라 fs의 약수가 아니고, 폴드백이 배음 빈에 겹치지 않는다.
"""

from dataclasses import dataclass, field
from functools import cache

import numpy as np
from scipy.signal import lfilter

FS = 48000
RF = 6347  # NAM A2 수용장(샘플). 이 구간 출력은 0 패딩 영향을 받으므로 분석에서 버린다
ANALYSIS_LEN = FS  # 1 s → 1 Hz 빈

S1_FREQS_HZ = (443, 1249, 2633)
S1_LEVEL_DBFS = -6.0  # 피크 기준

S2_SILENCE_S = 2
S2_BURST_S = 2
S2_TAIL_S = 1
S2_NOISE_RMS_DBFS = -18.0  # 잡음은 RMS 기준
NOISE_BAND_HZ = (20.0, 18000.0)

S3_ARTICULATIONS = ("single", "chord", "palm")
S3_LEVELS_DBFS = tuple(range(-42, 1, 3))  # 피크 기준, 15단계
S3_NOTE_S = 0.8
S3_DECAY_S = 6.0
# Karplus-Strong 현 주파수(Hz)와 T60(s)
S3_STRINGS_HZ = {
    "single": (196.0,),
    "chord": (82.41, 123.47, 164.81, 207.65),
    "palm": (82.41,),
    "decay": (196.0,),
}
S3_T60_S = {"single": 1.0, "chord": 1.0, "palm": 0.25, "decay": 3.5}

FEATURE_SINE_HZ = 109
FEATURE_SINE_LEVELS_DBFS = (-30, -20, -10, -3)  # 피크 기준
FEATURE_NOISE_LEVELS_DBFS = (-20, -12, -6)  # RMS 기준(−6 dBFS면 피크가 0 dBFS를 넘는다)

SEED = 20261128


@dataclass(frozen=True)
class Note:
    articulation: str
    level_dbfs: int
    start: int
    end: int


@dataclass(frozen=True)
class Stimulus:
    name: str
    signal: np.ndarray
    segments: dict[str, tuple[int, int]] = field(default_factory=dict)
    notes: tuple[Note, ...] = ()
    f0_hz: int | None = None


def _db(level_db: float) -> float:
    return 10.0 ** (level_db / 20.0)


def _freeze(x: np.ndarray) -> np.ndarray:
    y = np.asarray(x, dtype=np.float32)
    y.flags.writeable = False
    return y


def _sine(f0: int, level_dbfs: float, name: str) -> Stimulus:
    n = np.arange(RF + ANALYSIS_LEN)
    x = _db(level_dbfs) * np.sin(2 * np.pi * f0 * n / FS)
    return Stimulus(name, _freeze(x), {"analysis": (RF, RF + ANALYSIS_LEN)}, f0_hz=f0)


def band_noise(n: int, seed: int) -> np.ndarray:
    """20 Hz~18 kHz 벽돌 대역 제한 가우스 잡음(RMS 1, float64)."""
    spec = np.fft.rfft(np.random.default_rng(seed).standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / FS)
    spec[(f < NOISE_BAND_HZ[0]) | (f > NOISE_BAND_HZ[1])] = 0
    x = np.fft.irfft(spec, n)
    return x / np.sqrt(np.mean(x**2))


def _feature_noise(level_dbfs: int) -> Stimulus:
    x = band_noise(RF + ANALYSIS_LEN, SEED + 1)
    w = x[RF:]
    x = x * _db(level_dbfs) / np.sqrt(np.mean(w**2))
    return Stimulus(f"feat_noise_{level_dbfs}", _freeze(x), {"analysis": (RF, RF + ANALYSIS_LEN)})


def _s2() -> Stimulus:
    sil, burst, tail = S2_SILENCE_S * FS, S2_BURST_S * FS, S2_TAIL_S * FS
    x = np.zeros(sil + burst + tail)
    x[sil : sil + burst] = band_noise(burst, SEED + 2) * _db(S2_NOISE_RMS_DBFS)
    seg = {"silence": (0, sil), "burst": (sil, sil + burst), "tail": (sil + burst, len(x))}
    return Stimulus("s2", _freeze(x), seg)


def _pluck(f0: float, t60: float, n: int, seed: int, damped: bool) -> np.ndarray:
    """Karplus-Strong: y[n] = x[n] + ρ/2·(y[n−N] + y[n−N−1]), 지연 N = round(fs/f0)."""
    delay = round(FS / f0)
    rho = 10.0 ** (-3.0 / (f0 * t60))
    exc = np.zeros(n)
    exc[:delay] = np.random.default_rng(seed).uniform(-1, 1, delay)
    if damped:  # 팜뮤트: 둔한 어택
        exc[:delay] = np.convolve(exc[:delay], np.ones(8) / 8, mode="same")
    a = np.zeros(delay + 2)
    a[0] = 1.0
    a[delay] = a[delay + 1] = -rho / 2
    return lfilter([1.0], a, exc)


@cache
def _s3_shapes() -> dict[str, np.ndarray]:
    """주법별 피크 1로 정규화한 음 모양. 레벨만 바꿔 쓰므로 여기 한 번만 합성한다."""
    shapes = {}
    for i, (art, freqs) in enumerate(S3_STRINGS_HZ.items()):
        n = int((S3_DECAY_S if art == "decay" else S3_NOTE_S) * FS)
        x = sum(
            _pluck(f, S3_T60_S[art], n, SEED + 10 * i + j, art == "palm")
            for j, f in enumerate(freqs)
        )
        shapes[art] = x / np.max(np.abs(x))
    return shapes


def _s3() -> Stimulus:
    shapes = _s3_shapes()
    parts, notes, pos = [np.zeros(RF)], [], RF
    plan = [(art, lv) for art in S3_ARTICULATIONS for lv in S3_LEVELS_DBFS] + [("decay", 0)]
    for art, lv in plan:
        x = shapes[art] * _db(lv)
        parts.append(x)
        notes.append(Note(art, lv, pos, pos + len(x)))
        pos += len(x)
    return Stimulus("s3", _freeze(np.concatenate(parts)), notes=tuple(notes))


@cache
def _build() -> tuple[Stimulus, ...]:
    out = [_sine(f, S1_LEVEL_DBFS, f"s1_{f}") for f in S1_FREQS_HZ]
    out += [_s2(), _s3()]
    out += [_sine(FEATURE_SINE_HZ, lv, f"feat_sine_{lv}") for lv in FEATURE_SINE_LEVELS_DBFS]
    out += [_feature_noise(lv) for lv in FEATURE_NOISE_LEVELS_DBFS]
    return tuple(out)


def build_stimuli() -> dict[str, Stimulus]:
    """전체 자극 {이름: Stimulus}. 신호 배열은 읽기 전용이다."""
    return {s.name: s for s in _build()}


def total_duration_s() -> float:
    return sum(len(s.signal) for s in _build()) / FS
