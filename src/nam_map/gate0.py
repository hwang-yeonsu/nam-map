"""Gate 0: 캐비넷 누설 판별.

신호 규칙: slope < θ_slope 또는 cep > θ_cep → cab (S2 버스트 원출력).
층층이 판정: 라벨과 신호가 일치하고 두 측정값이 모두 θ±δ 밖일 때만 확정, 나머지는 needs_review.
채점은 δ 없이 임계값 하나로 이진 판정한다(확인 필요 범위로 합격선을 피하지 못하게).
채점 세트는 1회만 소모한다(consumed.json).
"""

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from scipy.signal import butter, sosfilt

from nam_map import dsp
from nam_map.store import write_json_atomic

FS = dsp.FS
MAX_FALSE_REJECT = 0.025
MIN_AMP_CAB = 50  # 검출률 ≥ 98%는 50개 기준(놓침 ≤ 1) — 더 작은 세트의 통과는 그 바를 못 보인다
DELTA_SCALE = 0.5
MAD_TO_STD = 1.4826
N_SYNTH_CAB = 24
SYNTH_CAB_SEED = 20261127
SYNTH_CAB_LEN = FS // 10  # 100 ms

Label = Literal["amp", "amp_cab"]
Verdict = Literal["pass", "cab", "needs_review"]


@dataclass(frozen=True)
class Gate0Measurement:
    slope_db_per_oct: float
    cep_peak_db: float


@dataclass(frozen=True)
class Gate0Thresholds:
    theta_slope: float
    theta_cep: float
    delta_slope: float
    delta_cep: float


@dataclass(frozen=True)
class Gate0Decision:
    verdict: Verdict
    measurement: Gate0Measurement


@dataclass(frozen=True)
class Gate0Calibration:
    thresholds: Gate0Thresholds
    false_reject_rate: float
    detection_real: float
    detection_synth: float
    n_negative: int
    n_positive_real: int
    n_positive_synth: int


class ScoringSetConsumed(RuntimeError):
    """이미 다른 임계값으로 채점한 세트를 다시 채점하려 했다."""


def measure(burst: np.ndarray) -> Gate0Measurement:
    """S2 버스트 정상 구간 원출력 → (5.5~14 kHz 기울기, 0.4~4 ms 켑스트럼 피크)."""
    return Gate0Measurement(dsp.spectral_slope_db_per_oct(burst), dsp.cepstrum_peak(burst)[0])


def signal_is_cab(m: Gate0Measurement, th: Gate0Thresholds) -> bool:
    return bool(m.slope_db_per_oct < th.theta_slope or m.cep_peak_db > th.theta_cep)


def judge(label: str | None, m: Gate0Measurement, th: Gate0Thresholds) -> Gate0Decision:
    if label not in ("amp", "amp_cab"):
        raise ValueError(f"Gate 0 라벨은 amp|amp_cab 이어야 한다: {label}")
    near = (
        abs(m.slope_db_per_oct - th.theta_slope) <= th.delta_slope
        or abs(m.cep_peak_db - th.theta_cep) <= th.delta_cep
    )
    cab = signal_is_cab(m, th)
    if near or cab != (label == "amp_cab"):
        return Gate0Decision("needs_review", m)
    return Gate0Decision("cab" if cab else "pass", m)


def robust_delta(values: np.ndarray) -> float:
    """δ = 1.4826·MAD × 0.5. MAD가 0이면 δ = 0(여유 폭 없이 임계값만 남는다)."""
    v = np.asarray(values, dtype=np.float64)
    if v.size == 0 or not np.all(np.isfinite(v)):
        raise ValueError("robust_delta: 비었거나 유한하지 않은 값")
    return float(MAD_TO_STD * np.median(np.abs(v - np.median(v))) * DELTA_SCALE)


def _arrays(ms: Sequence[Gate0Measurement]) -> tuple[np.ndarray, np.ndarray]:
    return (
        np.array([m.slope_db_per_oct for m in ms], dtype=np.float64),
        np.array([m.cep_peak_db for m in ms], dtype=np.float64),
    )


def _candidates(v: np.ndarray, below: bool) -> np.ndarray:
    """정렬된 고유값 사이 중점 + 바깥 한 개(규칙이 아무것도 잡지 않는 값)."""
    u = np.unique(v)
    mids = (u[:-1] + u[1:]) / 2
    return np.concatenate([[u[0] - 1.0], mids]) if below else np.concatenate([mids, [u[-1] + 1.0]])


def _flag_counts(s: np.ndarray, c: np.ndarray, th_s: np.ndarray, th_c: float) -> np.ndarray:
    """θ_cep 하나에 대해 모든 θ_slope 후보의 cab 판정 개수."""
    by_cep = int(np.sum(c > th_c))
    rest = np.sort(s[c <= th_c])
    return by_cep + np.searchsorted(rest, th_s, side="left")


def calibrate(
    negatives: Sequence[Gate0Measurement],
    pos_real: Sequence[Gate0Measurement],
    pos_synth: Sequence[Gate0Measurement],
    max_false_reject: float = MAX_FALSE_REJECT,
) -> Gate0Calibration:
    """오탈락 ≤ max_false_reject 조건에서 양성 전체(실제 IR + 합성 응답) 검출률 최대화.

    후보는 음성·양성 값을 합친 정렬 고유값의 중점이다. 동률이면 오탈락이 적은 쪽, 그다음
    덜 공격적인 쪽(θ_slope 작게, θ_cep 크게 — 처음 보는 앰프 전용의 오탈락을 줄이는 방향)을 고른다.
    """
    if len(negatives) == 0 or len(pos_real) + len(pos_synth) == 0:
        raise ValueError("calibrate: 음성 또는 양성 측정값이 없다")
    ns, nc = _arrays(negatives)
    ps, pc = _arrays([*pos_real, *pos_synth])
    th_s = _candidates(np.concatenate([ns, ps]), below=True)
    th_c = _candidates(np.concatenate([nc, pc]), below=False)
    best: tuple | None = None
    for tc in th_c[::-1]:  # θ_cep 큰 값부터 → 동률이면 먼저 찾은 것이 남는다
        fr = _flag_counts(ns, nc, th_s, tc) / len(ns)
        det = _flag_counts(ps, pc, th_s, tc)
        ok = np.flatnonzero(fr <= max_false_reject)
        if ok.size == 0:
            continue
        key = np.lexsort((ok, fr[ok], -det[ok]))[0]  # 검출 최대 → 오탈락 최소 → θ_slope 최소
        i = int(ok[key])
        cand = (int(det[i]), -float(fr[i]))
        if best is None or cand > best[0]:
            best = (cand, float(th_s[i]), float(tc))
    if best is None:
        raise ValueError("calibrate: 오탈락 예산을 만족하는 임계값이 없다")
    th = Gate0Thresholds(best[1], best[2], robust_delta(ns), robust_delta(nc))

    def rate(ms: Sequence[Gate0Measurement]) -> float:
        return float(np.mean([signal_is_cab(m, th) for m in ms])) if ms else float("nan")

    return Gate0Calibration(
        thresholds=th,
        false_reject_rate=rate(negatives),
        detection_real=rate(pos_real),
        detection_synth=rate(pos_synth),
        n_negative=len(negatives),
        n_positive_real=len(pos_real),
        n_positive_synth=len(pos_synth),
    )


def _rbj(kind: str, f0: float, q: float, gain_db: float = 0.0) -> np.ndarray:
    w0 = 2 * np.pi * f0 / FS
    cw, alpha, a_ = np.cos(w0), np.sin(w0) / (2 * q), 10 ** (gain_db / 40)
    if kind == "lowpass":
        b = [(1 - cw) / 2, 1 - cw, (1 - cw) / 2]
        a = [1 + alpha, -2 * cw, 1 - alpha]
    else:  # peaking
        b = [1 + alpha * a_, -2 * cw, 1 - alpha * a_]
        a = [1 + alpha / a_, -2 * cw, 1 - alpha / a_]
    return np.concatenate([np.array(b) / a[0], np.array(a) / a[0]])


def synth_cab_responses(n: int = N_SYNTH_CAB) -> list[np.ndarray]:
    """시드 고정 합성 캐비넷 응답(100 ms FIR, 에너지 1).

    2차 HP 60~120 Hz → 4차 공진 LP 3.5~7 kHz(같은 fc·Q의 RBJ LP 2단, Q 0.9~2.5)
    → 피크/노치 2개(200 Hz~5 kHz, ±3~9 dB, Q 0.7~3) → 마이크 지연 콤 부분 혼합(0.4~4.0 ms, 0.3~0.7).
    """
    out = []
    for i in range(n):
        rng = np.random.default_rng(SYNTH_CAB_SEED + i)
        lp_f, lp_q = rng.uniform(3500, 7000), rng.uniform(0.9, 2.5)
        sos = [butter(2, rng.uniform(60, 120), "high", fs=FS, output="sos")[0]]
        sos += [_rbj("lowpass", lp_f, lp_q)] * 2
        for _ in range(2):
            gain = rng.uniform(3, 9) * rng.choice([-1.0, 1.0])
            sos.append(_rbj("peaking", np.exp(rng.uniform(np.log(200), np.log(5000))),
                            rng.uniform(0.7, 3.0), gain))  # fmt: skip
        imp = np.zeros(SYNTH_CAB_LEN)
        imp[0] = 1.0
        h = sosfilt(np.array(sos), imp)
        d = round(rng.uniform(0.4e-3, 4.0e-3) * FS)
        h[d:] += rng.uniform(0.3, 0.7) * h[:-d].copy()
        out.append(h / np.sqrt(np.sum(h**2)))
    return out


def score(
    amp: Sequence[Gate0Measurement], amp_cab: Sequence[Gate0Measurement], th: Gate0Thresholds
) -> dict[str, float | int]:
    """이진 단일 임계값 채점: 앰프 전용 오탈락률, amp_cab 검출률."""
    if len(amp) == 0:  # 앰프 전용 쪽 최소 표본은 분할(split.MIN_PER_SIDE)이 이미 지킨다
        raise ValueError("score: 앰프 전용 채점 세트가 비었다")
    if len(amp_cab) < MIN_AMP_CAB:
        raise ValueError(f"score: amp_cab 양성 {len(amp_cab)}개 < {MIN_AMP_CAB}")
    return {
        "false_reject_rate": float(np.mean([signal_is_cab(m, th) for m in amp])),
        "detection_rate": float(np.mean([signal_is_cab(m, th) for m in amp_cab])),
        "n_amp": len(amp),
        "n_amp_cab": len(amp_cab),
    }


def fingerprint(obj: object) -> str:
    """정규화 JSON(sort_keys)의 sha256."""
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _load_consumed(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"records": []}


def score_once(
    path: Path,
    scoring_set_fp: str,
    threshold_fp: str,
    compute: Callable[[], dict],
    profile_ids: Sequence[str],
) -> dict:
    """채점 세트를 1회만 소모한다. 같은 (세트, 임계값) 지문이면 기록을 돌려주고 다시 계산하지
    않는다. 같은 세트를 — 또는 라벨·파일을 바꿔 구성만 달라진 세트라도 소모된 프로파일과 겹치면 —
    다른 임계값으로 채점하려 할 때 ScoringSetConsumed."""
    path = Path(path)
    data = _load_consumed(path)
    members = set(profile_ids)
    for rec in data["records"]:
        if rec["scoring_set_fingerprint"] == scoring_set_fp:
            if rec["threshold_fingerprint"] != threshold_fp:
                raise ScoringSetConsumed(
                    f"채점 세트 {scoring_set_fp[:12]}는 임계값 "
                    f"{rec['threshold_fingerprint'][:12]}로 이미 소모됐다 — "
                    "재조정 뒤에는 다시 채점할 수 없다"
                )
            return rec["results"]
    for rec in data["records"]:
        overlap = members & set(rec["profile_ids"])
        if overlap and rec["threshold_fingerprint"] != threshold_fp:
            raise ScoringSetConsumed(
                f"겹치는 프로파일 {len(overlap)}개가 임계값 {rec['threshold_fingerprint'][:12]}로 "
                "이미 채점됐다 — 구성을 바꿔도 다른 임계값으로 다시 채점할 수 없다"
            )
    results = compute()
    data["records"].append(
        {
            "scoring_set_fingerprint": scoring_set_fp,
            "threshold_fingerprint": threshold_fp,
            "profile_ids": sorted(members),
            "results": results,
        }
    )
    write_json_atomic(path, data)  # 1회 소모 기록이 반쯤 쓰이면 다시 채점할 수 있게 된다
    return results


def read_scoring(path: Path, scoring_set_fp: str, threshold_fp: str) -> dict:
    """리포트용: 채점 수치는 소모 기록에서만 읽는다. 임계값이 바뀌었으면 'consumed'."""
    for rec in _load_consumed(Path(path))["records"]:
        if rec["scoring_set_fingerprint"] == scoring_set_fp:
            if rec["threshold_fingerprint"] == threshold_fp:
                return {"status": "scored", "results": rec["results"]}
            return {"status": "consumed", "threshold_fingerprint": rec["threshold_fingerprint"]}
    return {"status": "not_scored"}
