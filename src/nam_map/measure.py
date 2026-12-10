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
입력 기준 맞춤: `.nam`에 metadata.input_level_dbu(0 dBFS가 몇 dBu인지)가 있으면 "features"만
INPUT_REF_DBU에 맞춘 입력으로 다시 잰다(`matched_features`). 캡처마다 기준이 달라 같은 dBFS로
쳐도 앰프가 받는 세기가 다르기 때문이다. gate0·qtech·loudness_gain_db는 맞추지 않은 값 그대로다
(캐비넷 확인·결함 검사·프리셋 OUTPUT 계산은 파일을 있는 그대로 쓴 결과다).
"""

import math
from collections.abc import Callable, Mapping, Sequence

import numpy as np

from nam_map import defects, dsp, features, gate0, qtech
from nam_map import stimuli as st

OUTPUT_NAMES = tuple(st.build_stimuli())
# NAM 플러그인 InputCalibrationLevel 기본값이자 Anagram 악기 입력 최대(+12 dBu)
INPUT_REF_DBU = 12.0

Runner = Callable[[np.ndarray], np.ndarray]


def run_stimuli(
    run: Runner, names: Sequence[str] = OUTPUT_NAMES, gain_db: float = 0.0
) -> dict[str, np.ndarray]:
    """자극을 하나씩(이어 붙이지 않고) 모델에 넣는다. 호출마다 쓰기 가능한 float32 사본.

    gain_db만큼 자극을 키워 넣는다. 0 dBFS를 넘어도 자르지 않는다(입력을 보정하는 NAM
    플레이어와 같다).
    """
    out = {}
    stims = st.build_stimuli()
    gain = np.float32(10 ** (gain_db / 20))
    for name in names:
        s = stims[name]
        y = np.asarray(run(s.signal * gain))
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


def input_delta_db(metadata: Mapping[str, object]) -> float | None:
    """입력 기준을 INPUT_REF_DBU로 맞추는 이득(dB). 파일에 입력 기준이 없으면 None."""
    level = metadata.get("input_level_dbu")
    if level is None:
        return None
    if isinstance(level, bool) or not isinstance(level, int | float) or not math.isfinite(level):
        raise ValueError(f"metadata.input_level_dbu가 유한한 수가 아니다: {level!r}")
    return INPUT_REF_DBU - float(level)


def matched_features(run: Runner, irs: Sequence[np.ndarray], delta_db: float) -> dict:
    """특징 자극을 delta_db만큼 키워 넣고 잰 feature. 라우드니스 이득도 그 출력으로 구한다."""
    outputs = run_stimuli(run, features.FEATURE_STIMULI, delta_db)
    return features.extract(outputs, dsp.loudness_gain_db(outputs["s3"], irs))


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
