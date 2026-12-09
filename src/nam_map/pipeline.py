"""라이브러리 평가와 읽기 시점 판정 조립(입력 판정·Gate 0·Q_tech).

저장하는 것은 원시 측정값(results/)·조정 결과(calibration/)·평가 기록뿐이다.
Gate 0 판정, σ, Q_tech는 저장하지 않고 호출할 때마다 현재 calibration 파일로 다시 계산한다.
입력 판정도 매번 라이브러리를 다시 읽어(현재 labels.json 반영) 구한다.

조정 모집단:
- `gate0 calibrate`: 조정용 앰프 전용 전체(판정 전이므로 거르지 않음)
- `qtech calibrate`: 조정용 앰프 전용 중 Gate 0 pass(needs_review 제외)
- 두 서브모델을 다 재고, 순위·조정 기준은 `max_value=1.0` 서브모델이다.
  Gate 0 판정도 1.0 서브모델 측정값으로 한다.
"""

import json
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, cast

import numpy as np
from scipy.signal import fftconvolve

from nam_map import dsp, gate0, listening, measure, qtech, runner
from nam_map import stimuli as st
from nam_map.models import Admission, AdmissionStatus
from nam_map.nam_file import NamFile, read_nam, validate_labels
from nam_map.split import Split, split_profiles
from nam_map.store import REFERENCE_IRS, Store, irs_sha256, write_json_atomic

RANK_MV = "1.0"  # 순위·조정 기준 서브모델 키(둘 다 재고 순위는 이것으로)
S2_ARRAY = "s2_out_1.0"  # Gate 0 합성 양성용 S2 원출력 전체(max_value=1.0)
REFERENCE_TONE = "82871"  # 대역 가중·라우드니스 정규화의 기준 IR 3개가 든 톤
DEFAULT_IR_DIR = Path("local/t3k/irs-t3k")
EVAL_LOG = "evaluate_log.json"  # store.root 아래: 추론 실패·실행 시간
# shortcut: 2026-12-01 라이브러리 262개의 라우드니스 이득 중앙값(약 −14 dB)을 0 dB로 둔 고정값.
# 라이브러리가 바뀌어도 이미 만든 프리셋과 맞게 고정한다. 페달에서 기준 출력을 재면 그 값으로 바꾼다
OUTPUT_REF_GAIN_DB = -14.0
GEAR_KEYS = ("gear_type", "gear_make", "gear_model", "tone_type")
HEARTBEAT_S = runner.HEARTBEAT_S


def mv_key(mv: float) -> str:
    return str(float(mv))


# ---- 평가 ----


def reference_irs(ir_dir: Path) -> list[np.ndarray]:
    paths = sorted((Path(ir_dir) / REFERENCE_TONE).glob("*.wav"))
    if not paths:
        raise FileNotFoundError(f"기준 IR 없음: {Path(ir_dir) / REFERENCE_TONE}/*.wav")
    return dsp.load_irs(paths)


def cab_irs(ir_dir: Path) -> tuple[list[np.ndarray], int]:
    """Gate 0 합성 양성용 실제 IR: `dsp.is_cab_ir` 통과분, 제외 개수."""
    paths = sorted(Path(ir_dir).rglob("*.wav"))
    if not paths:
        raise FileNotFoundError(f"IR 없음: {ir_dir}")
    irs = dsp.load_irs(paths)
    included = [h for h in irs if dsp.is_cab_ir(h)]
    return included, len(irs) - len(included)


def measure_file(irs: Sequence[np.ndarray], nf: NamFile):
    """워커 측정 함수: 서브모델마다 전체 자극 추론 → 원시 측정값. 1.0의 S2 원출력도 저장.

    입력 기준이 적힌 파일은 소리 특징만 기준 세기에 맞춰 다시 잰다(`measure.matched_features`).
    """
    delta = measure.input_delta_db(nf.metadata)
    subs, arrays = {}, {}
    for mv, model in nf.submodels:
        run = partial(runner.run, runner.load_submodel(model))
        outputs = measure.run_stimuli(run)
        subs[mv_key(mv)] = measure.measure_outputs(outputs, irs)
        if delta:  # 0이면 다시 재도 같다
            subs[mv_key(mv)]["features"] = measure.matched_features(run, irs, delta)
        if mv_key(mv) == RANK_MV:
            arrays[S2_ARRAY] = outputs["s2"]
    if RANK_MV not in subs:
        raise ValueError(f"max_value={RANK_MV} 서브모델 없음: {sorted(subs)}")
    return {"submodels": subs, "input_delta_db": delta}, arrays


def evaluate(
    library_dir: Path,
    store: Store,
    ir_dir: Path = DEFAULT_IR_DIR,
    workers: int = runner.DEFAULT_WORKERS,
    heartbeat_s: float = HEARTBEAT_S,
) -> list[runner.BatchRecord]:
    library_dir = Path(library_dir).resolve()
    paths = sorted(library_dir.rglob("*.nam"))
    if not paths:
        raise FileNotFoundError(f".nam 파일 없음: {library_dir}")
    irs = tuple(reference_irs(ir_dir))
    if workers < 1:  # 지문을 적기 전에 멈춘다 — 다른 IR 지문이 측정된 결과를 미측정으로 만든다
        raise ValueError(f"workers는 1 이상이어야 한다: {workers}")
    # 이번에 저장하는 결과가 이 지문을 단다. 읽는 쪽도 이 값과 비교하므로 측정 전에 적는다
    config = store.read_state("config") or {}
    store.write_state("config", {**config, REFERENCE_IRS: irs_sha256(irs)})
    labels = store.read_state("labels") or {}
    start = time.monotonic()
    records = runner.evaluate_batch(
        paths, library_dir, store, partial(measure_file, irs), labels, workers, heartbeat_s
    )
    store.write_state(
        "config", {**(store.read_state("config") or {}), "library_dir": str(library_dir)}
    )
    failures = {
        r.file.profile_id: r.admission.reason
        for r in records
        if r.admission.status is AdmissionStatus.FAILED
        # failed에는 reason이 늘 있다(Admission 검증)
        and cast(str, r.admission.reason).startswith(runner.MEASURE_FAILURE_PREFIXES)
    }
    run = {
        "elapsed_s": time.monotonic() - start,
        "workers": workers,
        "measured": sum(
            1 for r in records if r.admission.status is AdmissionStatus.INCLUDED and not r.cached
        ),
    }
    # 전부 캐시인 실행이 실제 측정 실행의 시간 기록을 지우지 않게 따로 보존한다
    last = run if run["measured"] else read_eval_log(store).get("last_measuring_run")
    write_json_atomic(
        store.root / EVAL_LOG,
        {"inference_failures": failures, **run, "last_measuring_run": last},
    )
    return records


def read_eval_log(store: Store) -> dict:
    path = store.root / EVAL_LOG
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


# ---- 프로파일 목록 ----


@dataclass(frozen=True)
class Profile:
    profile_id: str
    path: Path
    admission: Admission
    group_key: str | None
    group_key_is_fallback: bool
    has_esr: bool
    measured: bool
    metadata: dict[str, Any] = field(compare=False)  # .nam metadata — 다시 파싱하지 않게 보관

    @property
    def label(self) -> str | None:
        return self.admission.label


def library_dir(store: Store) -> Path:
    cfg = store.read_state("config") or {}
    if "library_dir" not in cfg:
        raise ValueError("라이브러리 경로가 없다 — `nam-map evaluate <dir>`를 먼저 실행해야 한다")
    return Path(cfg["library_dir"])


# (경로, 루트) → ((mtime_ns, size), 라벨 없이 읽은 NamFile — 가중치는 버린다).
# shortcut: mtime·크기가 같은 채 내용만 바뀐 파일은 못 잡는다. 프로세스 안에서만 유지한다.
_CATALOG: dict[tuple[Path, Path], tuple[tuple[int, int], NamFile]] = {}


def _catalog_entry(path: Path, root: Path) -> NamFile:
    try:
        st_ = path.stat()
    except OSError:  # 깨진 링크 등: read_nam이 읽기 실패(사유)로 판정한다. 캐시하지 않는다
        return read_nam(path, root)
    sig = (st_.st_mtime_ns, st_.st_size)
    hit = _CATALOG.get((path, root))
    if hit is None or hit[0] != sig:
        nf = replace(read_nam(path, root), submodels=[])
        if nf.admission.status is AdmissionStatus.FAILED:
            return nf  # 권한을 고치는 것처럼 mtime·크기가 그대로인 채 읽게 될 수 있다
        hit = (sig, nf)
        _CATALOG[path, root] = hit
    return hit[1]


def list_profiles(store: Store) -> list[Profile]:
    """현재 라벨로 판정한다. 바뀐 `.nam`만 다시 읽는다. 추론 실패는 평가 기록에서 가져온다."""
    root = library_dir(store)
    labels = store.read_state("labels") or {}
    validate_labels(labels)
    failures = read_eval_log(store).get("inference_failures", {})
    out = []
    for path in sorted(root.rglob("*.nam")):
        nf = _catalog_entry(path, root)
        if nf.profile_id in labels:  # 라벨은 gear_type보다 우선하므로 그 파일만 다시 판정한다
            nf = read_nam(path, root, labels)
        adm = nf.admission
        included = adm.status is AdmissionStatus.INCLUDED
        measured = included and store.has_result(nf.profile_id)
        if included and not measured and nf.profile_id in failures:
            adm = Admission.failed(failures[nf.profile_id])
        training = nf.metadata.get("training")
        out.append(
            Profile(
                profile_id=nf.profile_id,
                path=path,
                admission=adm,
                group_key=nf.group_key,
                group_key_is_fallback=nf.group_key_is_fallback,
                has_esr=isinstance(training, dict) and "validation_esr" in training,
                measured=measured,
                metadata=nf.metadata,
            )
        )
    return out


def included(profiles: Sequence[Profile], label: str | None = None) -> list[Profile]:
    return [
        p
        for p in profiles
        if p.admission.status is AdmissionStatus.INCLUDED and (label is None or p.label == label)
    ]


def require_measured(profiles: Sequence[Profile]) -> None:
    missing = [p for p in included(profiles) if not p.measured]
    if missing:
        raise ValueError(
            f"측정 안 된 포함 프로파일 {len(missing)}개 — `nam-map evaluate`를 다시 실행해야 한다"
        )


def amp_split(profiles: Sequence[Profile]) -> Split:
    # included는 그룹 키가 있을 때만 난다(nam_file). 없으면 split_profiles가 빈 키로 거절한다
    return split_profiles(
        [(p.profile_id, cast(str, p.group_key)) for p in included(profiles, "amp")]
    )


def tone_count(profiles: Sequence[Profile], ids) -> int:
    ids = set(ids)
    return len({p.group_key for p in profiles if p.profile_id in ids})


def rank_measurement(store: Store, profile_id: str) -> dict:
    return store.load_scalars(profile_id)["submodels"][RANK_MV]


def capture_info(store: Store, profile_id: str) -> dict:
    """프리셋에 넘길 것: 파일(<tone_id>/<model_id>.nam), 장비, 서브모델별 NAM 로더 Output 값.

    추천 대상과 같은 조건(Gate 0 pass, 결함 없음)이 아니면 넘기지 않는다.
    """
    profiles = list_profiles(store)
    p = next((p for p in profiles if p.profile_id == profile_id), None)
    if p is None:
        raise ValueError(f"라이브러리에 없는 캡처: {profile_id}")
    j = gate0_judgments(store, profiles).get(profile_id)
    if j is None or j.verdict != "pass":
        state = "측정 없음·제외 — `nam-map evaluate` 대상인지 확인" if j is None else j.verdict
        raise ValueError(f"Gate 0 pass가 아닌 캡처: {profile_id} (현재 {state})")
    if bad := qtech_defects(store, profiles)[profile_id]:
        raise ValueError(
            f"결함 캡처는 프리셋에 넘기지 않는다: {profile_id} (결함: {', '.join(bad)})"
        )
    submodels = store.load_scalars(profile_id)["submodels"]
    return {
        "profile_id": profile_id,
        "file": p.path.relative_to(library_dir(store)).as_posix(),
        "gear": {k: p.metadata.get(k) for k in GEAR_KEYS},
        # 모든 캡처를 같은 라우드니스로 맞추는 이득(기준 IR 경유)을 고정 기준만큼 옮긴 값
        "output_trim_db": {
            mv: round(m["loudness_gain_db"] - OUTPUT_REF_GAIN_DB, 1) for mv, m in submodels.items()
        },
    }


def gate0_measurement(store: Store, profile_id: str) -> gate0.Gate0Measurement:
    return gate0.Gate0Measurement(**rank_measurement(store, profile_id)["gate0"])


# ---- Gate 0 ----


def cab_positive(s2: np.ndarray, h: np.ndarray) -> gate0.Gate0Measurement:
    """S2 원출력 전체 ⊛ 캐비넷 응답 → 버스트 분석 구간 측정(음성과 같은 구간)."""
    a, b = st.build_stimuli()["s2"].segments["burst"]
    return gate0.measure(fftconvolve(np.asarray(s2, dtype=np.float64)[:b], h)[a + st.RF : b])


def calibrate_gate0(
    store: Store,
    real_irs: Sequence[np.ndarray],
    synth_irs: Sequence[np.ndarray],
    real_ir_excluded: int = 0,
    heartbeat_s: float = HEARTBEAT_S,
) -> gate0.Gate0Calibration:
    profiles = list_profiles(store)
    require_measured(profiles)
    ids = sorted(amp_split(profiles).calibration.profile_ids)
    neg, pos_real, pos_synth = [], [], []
    start = next_beat = time.monotonic()
    for i, pid in enumerate(ids):
        scalars, arrays = store.load_result(pid)
        neg.append(gate0.Gate0Measurement(**scalars["submodels"][RANK_MV]["gate0"]))
        s2 = arrays[S2_ARRAY]
        pos_real += [cab_positive(s2, h) for h in real_irs]
        pos_synth += [cab_positive(s2, h) for h in synth_irs]
        if time.monotonic() - next_beat >= heartbeat_s:
            print(
                f"[heartbeat] {time.monotonic() - start:.0f}s elapsed, {i + 1}/{len(ids)}",
                flush=True,
            )
            next_beat = time.monotonic()
    cal = gate0.calibrate(neg, pos_real, pos_synth)
    store.write_calibration(
        "gate0",
        {
            "thresholds": asdict(cal.thresholds),
            "false_reject_rate": cal.false_reject_rate,
            "detection_real": cal.detection_real,
            "detection_synth": cal.detection_synth,
            "n_negative": cal.n_negative,
            "n_positive_real": cal.n_positive_real,
            "n_positive_synth": cal.n_positive_synth,
            "real_ir_included": len(real_irs),
            "real_ir_excluded": real_ir_excluded,
            "calibration_tones": tone_count(profiles, ids),
            "input_fingerprint": gate0.fingerprint(ids),
        },
    )
    return cal


def gate0_thresholds(store: Store) -> gate0.Gate0Thresholds:
    data = store.read_calibration("gate0")
    if data is None:
        raise ValueError("캐비넷 확인 조정 없음 — `nam-map gate0 calibrate`를 먼저 실행해야 한다")
    return gate0.Gate0Thresholds(**data["thresholds"])


def thresholds_fingerprint(th: gate0.Gate0Thresholds) -> str:
    return gate0.fingerprint(asdict(th))


def _signal_judgments(store: Store, profiles: Sequence[Profile]) -> dict[str, gate0.Gate0Decision]:
    th = gate0_thresholds(store)
    return {
        p.profile_id: gate0.judge(p.label, gate0_measurement(store, p.profile_id), th)
        for p in included(profiles)
        if p.measured
    }


def gate0_decisions(store: Store) -> dict[str, str]:
    """사용자 청취 결정(마지막 것): profile_id → "pass" | "cab"."""
    return {
        r["profile_id"]: r["decision"]
        for r in store.read_state("listening") or []
        if r["kind"] == "gate0_decision"
    }


def decide_gate0(store: Store, profile_id: str, decision: str, ir_sha256: str) -> None:
    """needs_review 항목을 사용자가 기준 IR로 듣고 pass/cab으로 정한다."""
    if decision not in ("pass", "cab"):
        raise ValueError(f"결정은 pass|cab: {decision!r}")
    j = _signal_judgments(store, list_profiles(store)).get(profile_id)
    if j is None or j.verdict != "needs_review":
        raise ValueError(f"캐비넷 확인 필요 항목이 아니다: {profile_id}")
    listening.append_listening(
        store,
        "gate0_decision",
        {"profile_id": profile_id, "decision": decision, "ir_sha256": ir_sha256},
    )


def gate0_judgments(store: Store, profiles: Sequence[Profile]) -> dict[str, gate0.Gate0Decision]:
    """포함·측정된 amp/amp_cab 프로파일의 층층이 판정. 현재 calibration으로 매번 계산.

    신호 판정이 needs_review이고 사용자 결정이 있으면 그 결정을 쓴다.
    """
    j = _signal_judgments(store, profiles)
    for pid, d in gate0_decisions(store).items():
        if pid in j and j[pid].verdict == "needs_review":
            # 검증 없이 listening.json에서 읽은 값: decide_gate0만 pass|cab을 쓴다
            j[pid] = gate0.Gate0Decision(cast(gate0.Verdict, d), j[pid].measurement)
    return j


def gate0_pass_ids(store: Store, profiles: Sequence[Profile], ids) -> list[str]:
    j = gate0_judgments(store, profiles)
    return sorted(pid for pid in ids if j[pid].verdict == "pass")


# ---- Q_tech ----


def qtech_calibration_ids(store: Store, profiles: Sequence[Profile]) -> list[str]:
    return gate0_pass_ids(store, profiles, amp_split(profiles).calibration.profile_ids)


def calibrate_qtech(store: Store) -> qtech.Calibration:
    th = gate0_thresholds(store)
    profiles = list_profiles(store)
    require_measured(profiles)
    ids = qtech_calibration_ids(store, profiles)
    cal = qtech.calibrate([rank_measurement(store, pid)["qtech"] for pid in ids])
    store.write_calibration("qtech", {k: asdict(cal[k]) for k in qtech.METRICS})
    store.write_calibration(
        "qtech_meta",
        {
            "calibration_profiles": len(ids),
            "calibration_tones": tone_count(profiles, ids),
            "input_fingerprint": gate0.fingerprint(ids),
            "gate0_fingerprint": thresholds_fingerprint(th),
        },
    )
    return cal


QTECH_STALE = "기술 품질 조정을 지금 캡처 구성으로 다시 하지 못했다(측정 안 된 캡처 등) — 옛 기준"


def qtech_stale(store: Store, profiles: Sequence[Profile]) -> bool:
    """Q_tech 조정 뒤 그 모집단(조정용 앰프 전용 중 Gate 0 pass)이 바뀌었는가.

    Gate 0 결정 하나로도 바뀐다. 점수를 낼 때(`qtech_calibration`) 다시 조정하므로, 그 뒤에도
    참이면 다시 조정할 수 없는 상태다 — 화면·리포트가 한 줄로 알린다. 측정 안 된 캡처는 모집단
    밖으로 센다. 조정이 없으면 낡을 것도 없다. 지금 모집단을 만들 수 없으면 낡았다고 본다.
    """
    meta = store.read_calibration("qtech_meta")
    if meta is None:
        return False
    try:
        side = amp_split(profiles).calibration.profile_ids
        j = gate0_judgments(store, profiles)
    except (ValueError, OSError):  # 앰프 전용 부족·Gate 0 조정 없음·결과 사라짐: 모집단을 못 만든다
        return True
    ids = sorted(pid for pid in side if pid in j and j[pid].verdict == "pass")
    return meta["input_fingerprint"] != gate0.fingerprint(ids)


def qtech_calibration(store: Store, profiles: Sequence[Profile]) -> qtech.Calibration:
    """현재 Q_tech 조정. 조정 뒤 모집단이나 Gate 0 임계값이 바뀌었으면 지금 데이터로 다시 조정한다
    (결정적 계산이라 옛 값을 둘 까닭이 없다). 다시 조정할 수 없으면(측정 안 된 캡처 등) 모집단만
    바뀐 때는 옛 조정을 쓰고(`qtech_stale`가 알린다), 임계값이 바뀐 때는 에러다."""
    meta = store.read_calibration("qtech_meta")
    if meta is None:
        raise ValueError("기술 품질 조정 없음 — `nam-map qtech calibrate`를 먼저 실행해야 한다")
    moved = meta["gate0_fingerprint"] != thresholds_fingerprint(gate0_thresholds(store))
    if moved or qtech_stale(store, profiles):
        try:
            return calibrate_qtech(store)
        except ValueError:
            if moved:
                raise ValueError(
                    "캐비넷 확인 임계값이 바뀌었다 — 측정 안 된 캡처가 있어 기술 품질을 다시 "
                    "조정할 수 없다(`nam-map evaluate` 뒤 `nam-map qtech calibrate`)"
                ) from None
    return qtech.load_calibration(store.calibration_dir / "qtech.json")


def qtech_scores(
    store: Store, profiles: Sequence[Profile]
) -> dict[str, dict[str, qtech.QtechScore]]:
    """Gate 0 pass 프로파일만, 서브모델별 Q_tech(순위는 RANK_MV 기준)."""
    cal = qtech_calibration(store, profiles)
    j = gate0_judgments(store, profiles)
    out = {}
    for pid, d in j.items():
        if d.verdict != "pass":
            continue
        subs = store.load_scalars(pid)["submodels"]
        out[pid] = {mv: qtech.score(m["qtech"], cal) for mv, m in subs.items()}
    return out


def qtech_defects(store: Store, profiles: Sequence[Profile]) -> dict[str, tuple[str, ...]]:
    """Gate 0 pass 프로파일마다 RANK_MV 서브모델의 결함 지표(빈 튜플이면 통과). 조정과 무관하다."""
    return {
        pid: qtech.defects(rank_measurement(store, pid)["qtech"])
        for pid, d in gate0_judgments(store, profiles).items()
        if d.verdict == "pass"
    }


def usable_qtech(store: Store, profiles: Sequence[Profile]) -> dict[str, float]:
    """추천·골든 대상(Gate 0 pass이고 결함 검사 통과) → RANK_MV 서브모델의 Q_tech. id 정렬 순."""
    scores = qtech_scores(store, profiles)
    defects = qtech_defects(store, profiles)
    return {pid: scores[pid][RANK_MV].q for pid in sorted(scores) if not defects[pid]}


def esr_count(profiles: Sequence[Profile]) -> int:
    return sum(p.has_esr for p in profiles)
