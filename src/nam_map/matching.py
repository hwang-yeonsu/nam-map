"""톤 거리(계획 3.6, B1): 기준선 72D 가중 유클리드와 고차원 96D 블록별 마할라노비스 + ΔEQ.

- 표준화: 라이브러리(포함된 앰프 전용, Gate 0 pass, max_value=1.0) 기준 z-score.
  표준편차 0인 특징(모든 프로파일이 바닥값 등)은 정보가 없으므로 z = 0으로 둔다.
- 대역 가중 w(U7)는 특징에 미리 곱하지 않고 선형 블록 계량에만 넣는다: Ω_lin,w = √w·Ω_lin·√w.
- 기준점 μ_r = 골든 특징 평균. 정밀도 Ω = 라이브러리 블록별 Ledoit-Wolf(가중 없는 z).
- D = √(0.65·d_nl² + 0.25·d_post² + 0.10·d_pre²)(설계서 잠정값).
"""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares
from sklearn.covariance import LedoitWolf

from nam_map import dsp, features
from nam_map.models import EqBand

FS = dsp.FS
D_WEIGHTS = {"nl": 0.65, "post": 0.25, "pre": 0.10}
EQ_BANDS = 4
EQ_GAIN_DB = 4.5  # U6: 품질 제약(장비 한계는 ±18 dB)
EQ_FREQ_HZ = (100.0, 10_000.0)
EQ_Q = (0.5, 4.0)
EQ_INIT_HZ = (200.0, 800.0, 2500.0, 6000.0)
EQ_MAX_NFEV = 200
NL = slice(0, features.BLOCKS["lin"].start)
LIN = features.BLOCKS["lin"]
BASE_ERB = features.BASELINE_BLOCKS["erb"]
BASE_HARM = features.BASELINE_BLOCKS["harm"]


def band_centers_hz() -> np.ndarray:
    e = dsp.erb_band_edges()
    return np.sqrt(e[:-1] * e[1:])


def eq_response_db(bands: Sequence[tuple[float, float, float]], freqs: np.ndarray) -> np.ndarray:
    """RBJ 피킹 바이쿼드 (f, Q, dB) 직렬 연결의 크기 응답(dB)."""
    z = np.exp(-1j * 2 * np.pi * np.asarray(freqs, dtype=np.float64) / FS)
    out = np.zeros(len(z))
    for f0, q, g in bands:
        w0 = 2 * np.pi * f0 / FS
        alpha, a = np.sin(w0) / (2 * q), 10 ** (g / 40)
        b = (1 + alpha * a, -2 * np.cos(w0), 1 - alpha * a)
        d = (1 + alpha / a, -2 * np.cos(w0), 1 - alpha / a)
        h = (b[0] + b[1] * z + b[2] * z**2) / (d[0] + d[1] * z + d[2] * z**2)
        out += 20 * np.log10(np.abs(h))
    return out


def _zscore_params(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mean, std = x.mean(axis=0), x.std(axis=0)
    # 상수 열은 질의 값과 무관하게 z = 0. 평균이 1 ulp 어긋나 std가 1e-17이 되는 열도 상수다.
    return mean, np.where(np.ptp(x, axis=0) > 0, std, np.inf)


def _precision(z: np.ndarray) -> np.ndarray:
    return LedoitWolf().fit(z).precision_


@dataclass(frozen=True)
class Space:
    high_mean: np.ndarray
    high_std: np.ndarray
    base_mean: np.ndarray
    base_std: np.ndarray
    base_sw: np.ndarray  # 기준선 차원별 √w(ERB 64차원) / 1(배음 8차원)
    prec_nl: np.ndarray
    prec_lin_w: np.ndarray
    chol_lin_w: np.ndarray  # prec_lin_w = L·Lᵀ

    @classmethod
    def fit(cls, high: np.ndarray, base: np.ndarray, band_weights: np.ndarray) -> "Space":
        high, base = np.asarray(high, np.float64), np.asarray(base, np.float64)
        w = np.asarray(band_weights, np.float64)
        if high.ndim != 2 or high.shape[1] != len(features.NAMES):
            raise ValueError(f"고차원 특징 모양 오류: {high.shape}")
        if base.ndim != 2 or base.shape[1] != len(features.BASELINE_NAMES):
            raise ValueError(f"기준선 특징 모양 오류: {base.shape}")
        if len(high) != len(base) or len(high) < 2:
            raise ValueError(f"라이브러리 행 수 오류: high {len(high)}, base {len(base)} (≥ 2)")
        if w.shape != (dsp.N_ERB,) or not np.all(w > 0):
            raise ValueError("대역 가중은 양수 32개여야 한다")
        if not (np.isfinite(high).all() and np.isfinite(base).all()):
            raise ValueError("라이브러리 특징에 유한하지 않은 값")
        hm, hs = _zscore_params(high)
        bm, bs = _zscore_params(base)
        z = (high - hm) / hs
        sw = np.sqrt(w)
        prec_lin_w = sw[:, None] * _precision(z[:, LIN]) * sw[None, :]
        return cls(
            high_mean=hm,
            high_std=hs,
            base_mean=bm,
            base_std=bs,
            base_sw=np.concatenate([sw, sw, np.ones(BASE_HARM.stop - BASE_HARM.start)]),
            prec_nl=_precision(z[:, NL]),
            prec_lin_w=prec_lin_w,
            chol_lin_w=np.linalg.cholesky(prec_lin_w),
        )

    def z_high(self, x: np.ndarray) -> np.ndarray:
        return (np.asarray(x, np.float64) - self.high_mean) / self.high_std

    def z_base(self, x: np.ndarray) -> np.ndarray:
        return (np.asarray(x, np.float64) - self.base_mean) / self.base_std

    def baseline(self, x: np.ndarray, goldens: np.ndarray) -> tuple[float, dict[str, float]]:
        mu = self.z_base(_goldens(goldens)).mean(axis=0)
        e = self.base_sw * (self.z_base(x) - mu)
        br = {
            "erb": float(np.linalg.norm(e[BASE_ERB])),
            "harm": float(np.linalg.norm(e[BASE_HARM])),
        }
        return float(np.linalg.norm(e)), br

    def high(
        self, x: np.ndarray, goldens: np.ndarray
    ) -> tuple[float, dict[str, float], list[EqBand]]:
        mu = self.z_high(_goldens(goldens)).mean(axis=0)
        e = self.z_high(x) - mu
        pe = self.prec_nl @ e[NL]
        br = {
            f"nl_{name}": float(e[sl] @ pe[sl])
            for name, sl in features.BLOCKS.items()
            if name != "lin"
        }
        d_nl2 = float(e[NL] @ pe)
        e_lin = e[LIN]
        d_pre2 = float(e_lin @ self.prec_lin_w @ e_lin)
        bands, d_post = self._fit_eq(e_lin)
        d = np.sqrt(
            D_WEIGHTS["nl"] * d_nl2 + D_WEIGHTS["post"] * d_post**2 + D_WEIGHTS["pre"] * d_pre2
        )
        br |= {"d_nl": float(np.sqrt(d_nl2)), "d_pre": float(np.sqrt(d_pre2)), "d_post": d_post}
        return float(d), br, bands

    def high_bounds(self, xs: np.ndarray, goldens: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """ΔEQ 없이 구하는 D의 하한·상한(0 ≤ d_post ≤ d_pre). 행마다."""
        mu = self.z_high(_goldens(goldens)).mean(axis=0)
        e = self.z_high(np.atleast_2d(xs)) - mu
        nl2 = np.einsum("ij,jk,ik->i", e[:, NL], self.prec_nl, e[:, NL])
        pre2 = np.einsum("ij,jk,ik->i", e[:, LIN], self.prec_lin_w, e[:, LIN])
        base = D_WEIGHTS["nl"] * nl2 + D_WEIGHTS["pre"] * pre2
        return np.sqrt(base), np.sqrt(base + D_WEIGHTS["post"] * pre2)

    def top_high(self, xs: np.ndarray, goldens: np.ndarray, k: int):
        """D 오름차순 상위 k를 정확히 구한다(하한 순으로 ΔEQ를 풀다가 k번째 ≤ 다음 하한이면 멈춤).

        반환: (전체 행 순서 — 앞 k개는 정확한 D 순, 나머지는 하한 순, [(D, 분해, ΔEQ)] × k).
        """
        lb, _ = self.high_bounds(xs, goldens)
        by_lb = np.argsort(lb, kind="stable")
        exact: dict[int, tuple] = {}
        for i in by_lb:
            if len(exact) >= k and sorted(v[0] for v in exact.values())[k - 1] <= lb[i]:
                break
            exact[int(i)] = self.high(xs[i], goldens)
        top = sorted(exact, key=lambda i: (exact[i][0], i))[:k]
        chosen = set(top)
        order = [*top, *(int(i) for i in by_lb if i not in chosen)]
        return np.array(order), [exact[i] for i in top]

    def _fit_eq(self, e_lin: np.ndarray) -> tuple[list[EqBand], float]:
        """min_θ ‖e_lin + EQ_dB(θ)/σ_lin‖_{Ω_lin,w}. 파라미터는 (log10 f, Q, dB) × 4."""
        freqs, std, lt = band_centers_hz(), self.high_std[LIN], self.chol_lin_w.T

        def bands_of(p):
            return [(10 ** p[3 * i], p[3 * i + 1], p[3 * i + 2]) for i in range(EQ_BANDS)]

        def resid(p):
            return lt @ (e_lin + eq_response_db(bands_of(p), freqs) / std)

        x0 = np.ravel([(np.log10(f), 1.0, 0.0) for f in EQ_INIT_HZ])
        lo = np.tile([np.log10(EQ_FREQ_HZ[0]), EQ_Q[0], -EQ_GAIN_DB], EQ_BANDS)
        hi = np.tile([np.log10(EQ_FREQ_HZ[1]), EQ_Q[1], EQ_GAIN_DB], EQ_BANDS)
        # shortcut: 비볼록 피팅을 EQ_MAX_NFEV에서 멈춘다(무작위 특징에서 d_post 평균 +0.3%,
        # 4배 빠름). d_post는 d_pre에서 단조 감소하는 상계라 순위만 약간 보수적이다.
        # 더 정확해야 하면 해석적 야코비안으로 바꾼다.
        r = least_squares(
            resid,
            x0,
            bounds=(lo, hi),
            x_scale=np.tile([0.3, 1.0, 3.0], EQ_BANDS),
            max_nfev=EQ_MAX_NFEV,
        )
        if not np.all(np.isfinite(r.x)):
            raise ValueError("ΔEQ 피팅 실패: 유한하지 않은 파라미터")
        out = [
            EqBand(
                freq_hz=float(np.clip(f, *EQ_FREQ_HZ)),
                q=float(np.clip(q, *EQ_Q)),
                gain_db=float(np.clip(g, -EQ_GAIN_DB, EQ_GAIN_DB)),
            )
            for f, q, g in bands_of(r.x)
        ]
        return sorted(out, key=lambda b: b.freq_hz), float(np.linalg.norm(resid(r.x)))


def _goldens(goldens: np.ndarray) -> np.ndarray:
    g = np.asarray(goldens, np.float64)
    if g.ndim != 2 or len(g) == 0:
        raise ValueError("골든 특징이 없다 — 골든 캡처 지정 필요")
    return g
