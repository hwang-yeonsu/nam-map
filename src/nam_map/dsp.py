"""공용 DSP: 입력 검증, ERB 밴드, 회귀 기울기, 켑스트럼, 라우드니스, 기준 IR(U7).

스펙트럼 기반 측정은 무음(전력 0) 입력에서 값을 정의할 수 없으므로 ValueError로 멈춘다.
"""

from collections.abc import Sequence
from math import gcd
from pathlib import Path

import numpy as np
import pyloudnorm
import soundfile as sf
from scipy.signal import fftconvolve, resample_poly, welch

FS = 48000
N_ERB = 32
ERB_RANGE_HZ = (50.0, 12000.0)
SLOPE_BAND_HZ = (5500.0, 14000.0)
CEP_QUEFRENCY_S = (0.4e-3, 4.0e-3)
# 잡음 대역(18 kHz) 가장자리의 급경사가 켑스트럼에 번지지 않게 안쪽만 쓴다
CEP_BAND_HZ = (50.0, 16000.0)
CEP_ZERO_PAD = 16  # 퀘프렌시 격자 보간 배수
WELCH_NPERSEG = 4096
TARGET_LUFS = -18.0
BAND_WEIGHT_FLOOR = 0.1
CAB_IR_MAX_S = 1.0
CAB_IR_ENERGY_S = 0.2
CAB_IR_ENERGY_FRAC = 0.99


def check_signal(x: np.ndarray, name: str = "signal") -> np.ndarray:
    """1차원·비어 있지 않음·유한값을 확인하고 float64 사본을 돌려준다."""
    a = np.asarray(x)
    if a.ndim != 1:
        raise ValueError(f"{name}: 1차원 배열이어야 한다(ndim={a.ndim})")
    if a.size == 0:
        raise ValueError(f"{name}: 길이 0")
    if not np.all(np.isfinite(a)):
        raise ValueError(f"{name}: NaN/inf 포함")
    return a.astype(np.float64)


def _require_sound(x: np.ndarray, name: str) -> None:
    if not np.any(x):
        raise ValueError(f"{name}: 무음 입력 — 스펙트럼 측정을 정의할 수 없다")


def welch_psd(x: np.ndarray, name: str = "signal") -> tuple[np.ndarray, np.ndarray]:
    """Hann 4096 점, 50% 겹침 Welch 전력 스펙트럼 밀도."""
    x = check_signal(x, name)
    _require_sound(x, name)
    if len(x) < WELCH_NPERSEG:
        raise ValueError(f"{name}: 길이 {len(x)} < Welch 구간 {WELCH_NPERSEG}")
    return welch(x, FS, nperseg=WELCH_NPERSEG)


def erb_band_edges(n: int = N_ERB, fmin: float = ERB_RANGE_HZ[0], fmax: float = ERB_RANGE_HZ[1]):
    """ERB-rate(21.4·log10(1+0.00437 f)) 등간격 밴드 경계 n+1개(Hz)."""
    lo, hi = (21.4 * np.log10(1 + 0.00437 * f) for f in (fmin, fmax))
    rate = np.linspace(lo, hi, n + 1)
    return (10 ** (rate / 21.4) - 1) / 0.00437


def _erb_band_power(x: np.ndarray, nfft: int | None) -> np.ndarray:
    nfft = max(len(x), FS) if nfft is None else nfft
    p = np.abs(np.fft.rfft(x, nfft)) ** 2 / len(x)
    f = np.fft.rfftfreq(nfft, 1 / FS)
    idx = np.searchsorted(erb_band_edges(), f, side="right") - 1
    ok = (idx >= 0) & (idx < N_ERB)
    total = np.bincount(idx[ok], weights=p[ok], minlength=N_ERB)
    count = np.bincount(idx[ok], minlength=N_ERB)
    return total / count  # 밴드 폭에 치우치지 않게 빈 평균 전력


def erb_band_db(x: np.ndarray, nfft: int | None = None) -> np.ndarray:
    """ERB 32밴드(50 Hz~12 kHz) 평균 전력, dB. nfft 기본값 max(len, fs)로 1 Hz 이하 해상도."""
    x = check_signal(x)
    _require_sound(x, "erb_band_db")
    p = _erb_band_power(x, nfft)
    if not np.all(p > 0):
        raise ValueError("erb_band_db: 전력 0인 밴드가 있다 — dB로 나타낼 수 없다")
    return 10 * np.log10(p)


def spectral_slope_db_per_oct(x: np.ndarray, band: tuple[float, float] = SLOPE_BAND_HZ) -> float:
    """대역 안 Welch 스펙트럼 dB를 log2(f)에 선형 회귀한 기울기(dB/oct)."""
    f, p = welch_psd(x, "slope")
    m = (f >= band[0]) & (f <= band[1])
    if not np.all(p[m] > 0):
        raise ValueError("slope: 대역 안 전력 0 빈이 있다")
    return float(np.polyfit(np.log2(f[m]), 10 * np.log10(p[m]), 1)[0])


def cepstrum_peak(x: np.ndarray) -> tuple[float, float]:
    """대역 제한 실수 켑스트럼의 0.4~4.0 ms 최대 피크.

    Welch 로그 전력을 50 Hz~16 kHz에서 잘라 1차 추세를 빼고 Hann 창을 씌운 뒤 FFT한다
    (잡음 대역 밖 0 전력의 급경사가 켑스트럼 전체로 번지는 것을 막는다).
    반환: (피크 크기 / 창 안 중앙값의 dB, 피크 퀘프렌시 s).
    """
    f, p = welch_psd(x, "cepstrum")
    m = (f >= CEP_BAND_HZ[0]) & (f <= CEP_BAND_HZ[1])
    if not np.all(p[m] > 0):
        raise ValueError("cepstrum: 대역 안 전력 0 빈이 있다")
    logp = np.log(p[m])
    fm = f[m]
    logp = logp - np.polyval(np.polyfit(fm, logp, 1), fm)
    seg = logp * np.hanning(len(logp))
    nfft = CEP_ZERO_PAD * len(seg)
    c = np.abs(np.fft.rfft(seg, nfft))
    q = np.arange(len(c)) / (nfft * (f[1] - f[0]))
    w = (q >= CEP_QUEFRENCY_S[0]) & (q <= CEP_QUEFRENCY_S[1])
    k = int(np.argmax(c[w]))
    return float(20 * np.log10(c[w][k] / np.median(c[w]))), float(q[w][k])


def integrated_loudness(x: np.ndarray) -> float:
    """ITU-R BS.1770 통합 라우드니스(LUFS)."""
    x = check_signal(x)
    _require_sound(x, "integrated_loudness")
    lufs = pyloudnorm.Meter(FS).integrated_loudness(x)
    if not np.isfinite(lufs):
        raise ValueError("integrated_loudness: 게이트 아래 무음 수준 — 라우드니스 정의 불가")
    return float(lufs)


def loudness_gain_db(
    y: np.ndarray, irs: Sequence[np.ndarray], target: float = TARGET_LUFS
) -> float:
    """IR마다 (y ⊛ IR)을 target LUFS로 만드는 dB 이득을 구해 평균한다(U7)."""
    if len(irs) == 0:
        raise ValueError("loudness_gain_db: 기준 IR이 없다")
    y = check_signal(y, "y")
    return float(
        np.mean([target - integrated_loudness(fftconvolve(y, check_signal(h, "ir"))) for h in irs])
    )


def reference_band_weights(irs: Sequence[np.ndarray]) -> np.ndarray:
    """IR별 ERB 밴드 선형 전력의 평균 → 최댓값 1 정규화 → 바닥 0.1(U7)."""
    if len(irs) == 0:
        raise ValueError("reference_band_weights: 기준 IR이 없다")
    lin = np.mean([_erb_band_power(check_signal(h, "ir"), FS) for h in irs], axis=0)
    return np.maximum(lin / lin.max(), BAND_WEIGHT_FLOOR)


def load_irs(paths: Sequence[Path | str]) -> list[np.ndarray]:
    """mono WAV를 읽어 48 kHz로 리샘플(resample_poly). 파일 없음·다채널은 에러."""
    if len(paths) == 0:
        raise ValueError("load_irs: 경로가 없다")
    out = []
    for p in map(Path, paths):
        if not p.is_file():
            raise FileNotFoundError(f"IR 파일 없음: {p}")
        data, sr = sf.read(p, dtype="float64", always_2d=True)
        if data.shape[1] != 1:
            raise ValueError(f"{p}: mono가 아니다(채널 {data.shape[1]})")
        h = data[:, 0]
        if sr != FS:
            g = gcd(FS, sr)
            h = resample_poly(h, FS // g, sr // g)
        out.append(check_signal(h, str(p)))
    return out


def is_cab_ir(ir: np.ndarray) -> bool:
    """Gate 0 합성 양성용 IR 포함 기준: 길이 ≤ 1 s 이고 에너지 99%가 첫 200 ms 안."""
    h = check_signal(ir, "ir")
    _require_sound(h, "ir")
    if len(h) > CAB_IR_MAX_S * FS:
        return False
    e = np.cumsum(h**2)
    head = e[min(len(h), int(CAB_IR_ENERGY_S * FS)) - 1]
    return bool(head >= CAB_IR_ENERGY_FRAC * e[-1])
