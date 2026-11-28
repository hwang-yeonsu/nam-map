"""결함 주입: 지표와 독립인 출력단 변환 3종 × 강도 3 (계획 3.5).

상수는 M3 실행 전에 고정하고 test_defects.py가 값을 묶는다. 결과를 본 뒤에는 바꾸지 않는다.
- 에일리어싱: y + ε(c(y) − c4x(y)). c = clip(g·y/peak)·peak(fs, 오버샘플 없음), c4x = 같은 클립을
  4× 오버샘플로. c = g·y + r(y)(r = 클리핑 잔차)로 쓰고, c4x는 잔차만 오버샘플한다:
  c4x(y) = g·y + down4(r(up4(y))). 선형 경로가 리샘플 왕복을 타지 않으므로 클립이 안 걸린
  구간(무음 등)은 정확히 그대로다.
- 고역 링잉: y + ε(y ⊛ h), h = 9/10.5/12 kHz 감쇠 정현파 합. "감쇠 100 ms" = T60(−60 dB)으로
  읽고 h를 100 ms FIR로 자른다(S1 프리롤 6347 샘플 안에 과도 응답이 끝나 분석 창은 정상 상태).
  ε는 더해진 성분 RMS가 y RMS 대비 −30/−24/−18 dB가 되게 출력마다 정한다.
- 게이트 끊김: S3 음마다, 피크 뒤 10 ms 블록 RMS가 그 음 피크 블록 −30 dB 아래인 블록에서만
  이득 0/1을 전환 확률 p로 마르코프 전환(시작 1, 시드 고정).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from scipy.signal import fftconvolve, resample_poly

from nam_map import dsp
from nam_map import stimuli as st

FS = st.FS
ALIAS_GAINS = (2.0, 4.0, 8.0)
ALIAS_EPS = 1.0
OVERSAMPLE = 4
RING_FREQS_HZ = (9000.0, 10500.0, 12000.0)
RING_T60_S = 0.1
RING_LEVELS_DB = (-30.0, -24.0, -18.0)
GATE_SWITCH_PROBS = (0.1, 0.3, 0.5)
GATE_BLOCK = FS // 100  # 10 ms
GATE_TAIL_DB = -30.0
GATE_SEED = 20261128
DEFECT_STIMULI = tuple(f"s1_{f}" for f in st.S1_FREQS_HZ) + ("s2", "s3")


@dataclass(frozen=True)
class Variant:
    kind: str  # alias | ring | gate
    strength: int  # 0(약)..2(강)
    param: float  # g | dB | 전환 확률

    @property
    def name(self) -> str:
        return f"{self.kind}_{self.strength}"


VARIANTS = tuple(
    Variant(kind, i, p)
    for kind, params in (
        ("alias", ALIAS_GAINS),
        ("ring", RING_LEVELS_DB),
        ("gate", GATE_SWITCH_PROBS),
    )
    for i, p in enumerate(params)
)


def alias(y: np.ndarray, g: float) -> np.ndarray:
    y = dsp.check_signal(y, "alias input")
    peak = float(np.max(np.abs(y)))
    if peak == 0.0:
        return y  # c(0) − c4x(0) = 0

    def resid(v: np.ndarray) -> np.ndarray:
        return np.clip(g * v / peak, -1.0, 1.0) * peak - g * v

    r4 = resample_poly(resid(resample_poly(y, OVERSAMPLE, 1)), 1, OVERSAMPLE)[: len(y)]
    return y + ALIAS_EPS * (resid(y) - r4)


def _ring_ir() -> np.ndarray:
    t = np.arange(int(RING_T60_S * FS)) / FS
    env = 10 ** (-3 * t / RING_T60_S)
    return sum(np.sin(2 * np.pi * f * t) for f in RING_FREQS_HZ) * env


def ring(y: np.ndarray, level_db: float) -> np.ndarray:
    y = dsp.check_signal(y, "ring input")
    r = fftconvolve(y, _ring_ir())[: len(y)]
    rms_r = float(np.sqrt(np.mean(r**2)))
    if rms_r == 0.0:
        raise ValueError("ring: 무음 출력 — ε를 정할 수 없다")
    eps = 10 ** (level_db / 20) * float(np.sqrt(np.mean(y**2))) / rms_r
    return y + eps * r


def gate(y: np.ndarray, notes: Sequence[st.Note], p: float) -> np.ndarray:
    y = dsp.check_signal(y, "gate input")
    out = y.copy()
    rng = np.random.default_rng(GATE_SEED)
    for n in notes:
        nb = (n.end - n.start) // GATE_BLOCK
        if nb == 0:
            continue
        blocks = out[n.start : n.start + nb * GATE_BLOCK].reshape(nb, GATE_BLOCK)  # 뷰
        db = 10 * np.log10(np.mean(blocks**2, axis=1) + 1e-30)
        pk = int(np.argmax(db))
        state = 1.0
        for k in range(pk + 1, nb):
            if db[k] >= db[pk] + GATE_TAIL_DB:
                state = 1.0
                continue
            if rng.random() < p:
                state = 1.0 - state
            blocks[k] *= state
    return out


def apply_variant(outputs: Mapping[str, np.ndarray], v: Variant) -> dict[str, np.ndarray]:
    """결함 변형 출력 사전. 대상 밖 자극은 원본 배열을 그대로 둔다(입력은 바꾸지 않음)."""
    out = dict(outputs)
    match v.kind:
        case "alias":
            for k in DEFECT_STIMULI:
                out[k] = alias(outputs[k], v.param)
        case "ring":
            for k in DEFECT_STIMULI:
                out[k] = ring(outputs[k], v.param)
        case "gate":
            out["s3"] = gate(outputs["s3"], st.build_stimuli()["s3"].notes, v.param)
        case _:
            raise ValueError(f"알 수 없는 결함 종류: {v.kind}")
    return out
