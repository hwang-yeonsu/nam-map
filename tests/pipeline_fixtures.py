"""파이프라인·검증 테스트용 합성 라이브러리: 실제 `.nam` 파일(작은 WaveNet) + 가짜 원시 측정값.

추론 없이 store에 측정값을 직접 써서, 판정·모집단·채점 배선을 빠르게 시험한다.
측정값은 프로파일마다 서로 달라(인덱스 i로 오프셋) 측정값 집합 = 프로파일 집합으로 비교할 수 있다.
"""

import json
from dataclasses import dataclass
from itertools import count
from pathlib import Path

import numpy as np
from fixtures import a2_dict, write_nam

from nam_map import stimuli as st
from nam_map.split import split_of
from nam_map.store import REFERENCE_IRS, Store, write_json_atomic

PASS_SLOPE, PASS_CEP = -3.0, 2.0
CAB_SLOPE = -40.0
NEAR_SLOPE = -17.8  # 테스트 임계값 θ=−18, δ=1 안
TEST_THRESHOLDS = {"theta_slope": -18.0, "theta_cep": 10.0, "delta_slope": 1.0, "delta_cep": 0.5}


def tones_on(side: int, n: int, prefix: str = "tone") -> list[str]:
    out = []
    for i in count():
        if split_of(k := f"{prefix}{i}") == side:
            out.append(k)
            if len(out) == n:
                return out
    raise AssertionError("unreachable")


@dataclass(frozen=True)
class Spec:
    name: str
    tone: str
    gear_type: str
    slope: float = PASS_SLOPE
    cep: float = PASS_CEP


@dataclass(frozen=True)
class Entry:
    spec: Spec
    index: int
    path: Path
    profile_id: str

    @property
    def side(self) -> int:
        return split_of(self.spec.tone)


def default_specs(per_side_tones: int = 6, per_tone: int = 4) -> list[Spec]:
    """양쪽 앰프 전용 각 24개 + 특이 측정값 + amp_cab 2 + pedal 1."""
    specs = []
    for side in (0, 1):
        for t in tones_on(side, per_side_tones):
            for j in range(per_tone):
                specs.append(Spec(f"{t}-{j}", t, "amp"))
    cal_tone, score_tone = tones_on(0, 1)[0], tones_on(1, 1)[0]
    specs += [
        Spec("cal-cab-like", cal_tone, "amp", slope=CAB_SLOPE),  # 신호 cab → needs_review
        Spec("cal-near", cal_tone, "amp", slope=NEAR_SLOPE),  # 경계 → needs_review
        Spec("score-cab-like", score_tone, "amp", slope=CAB_SLOPE),
        Spec("cab-hit", "cabtone", "amp_cab", slope=CAB_SLOPE),
        Spec("cab-miss", "cabtone", "amp_cab"),
        Spec("pedal", "pedaltone", "pedal"),
    ]
    return specs


def qtech_raw(i: int) -> dict[str, float]:
    return {
        "asr_db": -60.0 + 0.1 * i,
        "ring_peak_db": 2.0 + 0.01 * i,
        "silence_rms_dbfs": -90.0 + 0.1 * i,
        "dc_db": -100.0 + 0.1 * i,
        "mono_violation_rate": 0.0,
        "tail_dropout_ratio": 0.0,
    }


def gate0_raw(spec: Spec, i: int) -> dict[str, float]:
    # 오프셋은 판정을 바꾸지 않을 만큼 작게(1e-3 dB), 그래도 프로파일마다 다르게
    return {"slope_db_per_oct": spec.slope + 1e-3 * i, "cep_peak_db": spec.cep + 1e-4 * i}


def features_raw(spec: Spec, i: int) -> dict[str, list[float]]:
    """톤마다 중심이 다르고(톤 이름 시드) 프로파일마다 작은 잡음(i 시드)이 붙은 특징."""
    center = np.random.default_rng(int.from_bytes(spec.tone.encode()[-4:], "big"))
    noise = np.random.default_rng(1000 + i)
    return {
        "high_dim": (center.normal(0, 5, 96) + noise.normal(0, 1, 96)).tolist(),
        "baseline": (center.normal(0, 5, 72) + noise.normal(0, 1, 72)).tolist(),
    }


def measurement(spec: Spec, i: int) -> dict:
    return {
        "loudness_gain_db": 0.0,
        "gate0": gate0_raw(spec, i),
        "qtech": qtech_raw(i),
        "features": features_raw(spec, i),
    }


S2_LEN = len(st.build_stimuli()["s2"].signal)


def build_library(tmp: Path, specs: list[Spec] | None = None, measure: bool = True):
    """(store, entries). store.root = tmp/state, 라이브러리 = tmp/lib."""
    import hashlib

    specs = default_specs() if specs is None else specs
    lib = tmp / "lib"
    store = Store(root=tmp / "state")
    store.write_state("config", {"library_dir": str(lib.resolve())})
    s2 = np.tanh(2 * st.build_stimuli()["s2"].signal.astype(np.float64)).astype(np.float32)
    entries = []
    for i, spec in enumerate(specs):
        meta = {
            "gear_type": spec.gear_type,
            "gear_make": "Acme",
            "gear_model": spec.tone,
            "gain": (i % 10) / 10,
        }
        path = write_nam(lib, a2_dict(metadata=meta, seed=i), tone_id=spec.tone, name=f"{i}.nam")
        pid = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append(Entry(spec, i, path, pid))
        if measure and spec.gear_type in ("amp", "amp_cab"):
            m = measurement(spec, i)
            store.save_result(pid, {"submodels": {"0.5": m, "1.0": m}}, {"s2_out_1.0": s2})
    return store, entries


def write_gate0_thresholds(store: Store, **overrides: float) -> dict:
    th = {**TEST_THRESHOLDS, **overrides}
    store.write_calibration("gate0", {"thresholds": th})
    return th


def by_name(entries: list[Entry]) -> dict[str, Entry]:
    return {e.spec.name: e for e in entries}


def drop_result_inputs(store: Store) -> int:
    """결과를 측정 입력 필드가 생기기 전 모양으로 되돌린다(엔진 수정을 머지한 직후). 되돌린 수."""
    paths = sorted(store.results_dir.glob("*.json"))
    for p in paths:
        meta = json.loads(p.read_text(encoding="utf-8"))
        del meta["stimuli_sha256"], meta[REFERENCE_IRS]
        write_json_atomic(p, meta)
    return len(paths)


def set_qtech_raw(store: Store, profile_id: str, mv: str = "1.0", **over: float) -> None:
    """저장된 측정값에서 한 서브모델의 Q_tech 원시 지표만 덮어쓴다(결함 캡처를 만들 때 쓴다)."""
    scalars, arrays = store.load_result(profile_id)
    scalars["submodels"][mv]["qtech"].update(over)
    store.save_result(profile_id, scalars, arrays)


# ---- 결함 회귀용 가짜 측정(워커에서 실행되므로 최상위 함수) ----

FAKE_BASE = qtech_raw(0)


def fake_defect_measure(nf):
    """모든 변형이 ASR을 10 dB 악화시키되, gate_0만 원본과 같다(엄격 부등호 실패)."""
    from nam_map import defects

    worse = {**FAKE_BASE, "asr_db": FAKE_BASE["asr_db"] + 10.0}
    variants = {
        v.name: (dict(FAKE_BASE) if v.name == "gate_0" else worse) for v in defects.VARIANTS
    }
    return {"base": dict(FAKE_BASE), "variants": variants}, {}


def set_features(store: Store, profile_id: str, high_dim, mv: str = "1.0") -> None:
    """저장된 측정값에서 한 서브모델의 96차원 특징만 덮어쓴다(소리 점수를 정해 놓을 때 쓴다)."""
    scalars, arrays = store.load_result(profile_id)
    scalars["submodels"][mv]["features"]["high_dim"] = [float(x) for x in high_dim]
    store.save_result(profile_id, scalars, arrays)


def write_retired_leftovers(store: Store, ir_sha256: str = "a" * 64):
    """골든 거리 추천과 그 검증(2026-11-30 폐기)이 실제 루트에 남긴 파일·청취 기록을 쓴다.

    (listening.json에 넣은 옛 기록, {남은 파일: 내용}). 모양은 폐기 직전 코드가 쓰던 그대로다.
    """
    h = [f"{i:064x}" for i in range(1, 5)]
    clips = {"di": "b" * 64}
    trial = {
        "archetype": "Blues_EoB_Vocal",
        "golden": h[0],
        "recommendation": h[1],
        "options": [h[2], h[1], h[3]],
        "control_ranks": [6, 9],
        "gain_diffs": None,
    }
    head = {"method": "baseline", "seed": 2, "ir_sha256": ir_sha256, "di_clips": clips}
    grade = {
        "kind": "blind_grade",
        **head,
        "correct": [True] * 7 + [False] * 3,
        "n_correct": 7,
        "passed": True,
        "trials_sha256": "c" * 64,
    }
    hit = {"trials": 12, "hits": 9, "rate": 0.75, "dropped_goldens": 0}
    files = {
        store.state_dir / "blind_baseline.json": {**head, "trials": [trial] * 10},
        store.state_dir / "blind_baseline_answers.json": [h[2], h[1]],
        store.root / "verify" / "proxy.json": {
            "n_groups": 4,
            "group_sizes": [3, 3, 4, 5],
            "baseline": hit,
            "high_dim": hit,
        },
    }
    for path, data in files.items():
        write_json_atomic(path, data)
    store.write_state("listening", [grade])
    return [grade], {path: path.read_bytes() for path in files}
