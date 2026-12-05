"""측정 오케스트레이션: 모델 호출 → 자극별 출력 → 원시 측정값.

출력 사전 구조(특징 추출 `features.py`가 여기서 더 꺼낸다):
    outputs: dict[str, np.ndarray]
      키 = OUTPUT_NAMES(= stimuli.build_stimuli() 순서): s1_<f0>, s2, s3, feat_sine_<dB>,
      feat_noise_<dB>. 값 = float32, 길이 = 해당 자극 길이.
원시 측정값(판정·점수 아님, 캐시 대상):
    {"loudness_gain_db": float,
     "gate0": {"slope_db_per_oct", "cep_peak_db"},      # S2 버스트 원출력(이득 무관)
     "qtech": {qtech.METRICS 6개},                       # 라우드니스 이득을 곱한 원출력
     "features": {"high_dim": 96, "baseline": 72}}       # features.extract(변형은 생략)
"""

from collections.abc import Callable, Mapping, Sequence

import numpy as np

from nam_map import defects, dsp, features, gate0, qtech
from nam_map import stimuli as st

OUTPUT_NAMES = tuple(st.build_stimuli())

Runner = Callable[[np.ndarray], np.ndarray]


def run_stimuli(run: Runner) -> dict[str, np.ndarray]:
    """자극을 하나씩(이어 붙이지 않고) 모델에 넣는다. 호출마다 쓰기 가능한 float32 사본."""
    out = {}
    for name, s in st.build_stimuli().items():
        y = np.asarray(run(s.signal.copy()))
        if y.ndim != 1 or len(y) != len(s.signal):
            raise ValueError(f"{name}: 출력 모양 {y.shape} ≠ 입력 길이 {len(s.signal)}")
        dsp.check_signal(y, name)
        out[name] = y.astype(np.float32)
    return out


def measure_outputs(
    outputs: Mapping[str, np.ndarray],
    irs: Sequence[np.ndarray] | None = None,
    gain_db: float | None = None,
    with_features: bool = True,
) -> dict:
    """출력 사전 → 원시 측정값. gain_db가 없으면 S3 ⊛ 기준 IR로 구한다."""
    if gain_db is None:
        if not irs:
            raise ValueError("measure_outputs: 라우드니스 이득을 구할 기준 IR이 없다")
        gain_db = dsp.loudness_gain_db(outputs["s3"], irs)
    a, b = st.build_stimuli()["s2"].segments["burst"]
    g0 = gate0.measure(np.asarray(outputs["s2"])[a + st.RF : b])
    out = {
        "loudness_gain_db": float(gain_db),
        "gate0": {"slope_db_per_oct": g0.slope_db_per_oct, "cep_peak_db": g0.cep_peak_db},
        "qtech": qtech.raw_metrics(outputs, gain_db),
    }
    if with_features:
        out["features"] = features.extract(outputs, gain_db)
    return out


def measure_model(run: Runner, irs: Sequence[np.ndarray]) -> dict:
    return measure_outputs(run_stimuli(run), irs)


def measure_variants(outputs: Mapping[str, np.ndarray], gain_db: float) -> dict[str, dict]:
    """결함 변형 9개를 이미 계산한 출력에 적용해 다시 잰다.

    변형은 원본의 라우드니스 이득을 그대로 쓴다. 결함은 정규화 뒤 출력단에 더한 변환으로 보고,
    이득을 다시 구하면 결함이 레벨 지표(무음 RMS·DC)까지 흔들어 분리가 깨지기 때문이다.
    """
    return {
        v.name: measure_outputs(
            defects.apply_variant(outputs, v), gain_db=gain_db, with_features=False
        )
        for v in defects.VARIANTS
    }
