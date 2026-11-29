"""Gate 0 1회 채점, 결함 주입 회귀, 숨긴 골든·대리·블라인드·Spearman 상태 배선(계획 3.3~3.7).

블라인드·Spearman의 순수 계산은 `listening.py`에 있고, 여기서는 상태(state 디렉터리)와 묶는다.
"""

import json
from collections.abc import Sequence
from functools import partial
from pathlib import Path

import numpy as np
from pydantic import ValidationError

from nam_map import (
    archetypes,
    defects,
    gate0,
    listening,
    measure,
    pipeline,
    qtech,
    recommend,
    render,
    runner,
)
from nam_map.nam_file import NamFile
from nam_map.store import Store, write_json_atomic

SCORING_BASIS = "라벨 기준 잠정(엇갈림은 사용자 청취 확정 전) — 예비 실측"
CONSUMED = "consumed.json"
NORMAL_SET = "normal_set.json"
HALVES = ("calibration", "scoring")
PROXY_FILE = "verify/proxy.json"  # store.root 아래(집계만)
# 결함 종류 → 그 결함을 결함 검사 선(`qtech.FAIL_LINE`)에서 잡아야 하는 지표
LINE_METRIC = {"alias": "asr_db", "ring": "ring_peak_db", "gate": "tail_dropout_ratio"}
QTECH_SAMPLE = "qtech_sample.json"  # state 디렉터리 아래


# ---- Gate 0 채점 ----


def _scoring_sets(store: Store, profiles: Sequence[pipeline.Profile]):
    """(채점용 앰프 전용 id, 로컬 amp_cab id). 둘 다 정렬."""
    pipeline.require_measured(profiles)
    amp = sorted(pipeline.amp_split(profiles).scoring.profile_ids)
    cab = sorted(p.profile_id for p in pipeline.included(profiles, "amp_cab"))
    return amp, cab


def _fingerprints(store: Store, amp: list[str], cab: list[str]) -> tuple[str, str]:
    th = pipeline.gate0_thresholds(store)
    return gate0.fingerprint({"amp": amp, "amp_cab": cab}), pipeline.thresholds_fingerprint(th)


def score_gate0(
    store: Store,
    rehearsal_dir: Path | None = None,
    real_irs: Sequence[np.ndarray] | None = None,
) -> dict:
    """채점용 앰프 전용 오탈락률 + 로컬 amp_cab 검출률(예비). 세트당 1회만 소모한다.

    rehearsal_dir가 있으면 리허설: 조정용 앰프 전용을 음성, 그 S2 ⊛ real_irs를 양성으로 채점하고
    소모 기록은 rehearsal_dir에만 쓴다(실제 채점 세트와 state는 건드리지 않는다).
    """
    th = pipeline.gate0_thresholds(store)
    profiles = pipeline.list_profiles(store)
    if rehearsal_dir is not None:
        if not real_irs:
            raise ValueError("리허설에는 캐비넷 IR이 하나 이상 필요하다")
        amp = sorted(pipeline.amp_split(profiles).calibration.profile_ids)
        pipeline.require_measured(profiles)

        def compute() -> dict:
            neg = [pipeline.gate0_measurement(store, pid) for pid in amp]
            pos = [
                pipeline.cab_positive(store.load_result(pid)[1][pipeline.S2_ARRAY], h)
                for pid in amp
                for h in real_irs
            ]
            tones = pipeline.tone_count(profiles, amp)
            return {
                **gate0.score(neg, pos, th),
                "n_amp_tones": tones,
                "n_amp_cab_tones": tones,
                "positive_source": "rehearsal_calibration_synthetic",
                "basis": SCORING_BASIS,
            }

        rehearsal_dir = Path(rehearsal_dir)
        rehearsal_dir.mkdir(parents=True, exist_ok=True)
        set_fp = gate0.fingerprint({"rehearsal_amp": amp, "n_irs": len(real_irs)})
        return gate0.score_once(
            rehearsal_dir / CONSUMED, set_fp, pipeline.thresholds_fingerprint(th), compute, amp
        )

    amp, cab = _scoring_sets(store, profiles)

    def compute() -> dict:
        return {
            **gate0.score(
                [pipeline.gate0_measurement(store, pid) for pid in amp],
                [pipeline.gate0_measurement(store, pid) for pid in cab],
                th,
            ),
            "n_amp_tones": pipeline.tone_count(profiles, amp),
            "n_amp_cab_tones": pipeline.tone_count(profiles, cab),
            "positive_source": "local_amp_cab",
            "basis": SCORING_BASIS,
        }

    store.state_dir.mkdir(parents=True, exist_ok=True)
    set_fp, th_fp = _fingerprints(store, amp, cab)
    return gate0.score_once(store.state_dir / CONSUMED, set_fp, th_fp, compute, amp + cab)


def gate0_scoring_status(store: Store, profiles: Sequence[pipeline.Profile]) -> dict:
    """리포트용: 채점 수치는 소모 기록에서만 읽는다(다시 계산하지 않음)."""
    amp, cab = _scoring_sets(store, profiles)
    return gate0.read_scoring(store.state_dir / CONSUMED, *_fingerprints(store, amp, cab))


# ---- 결함 주입 회귀 ----


def measure_defects(irs: Sequence[np.ndarray], nf: NamFile):
    """워커 측정 함수: max_value=1.0 서브모델 원본·변형 9개의 Q_tech 원시 지표."""
    models = [m for mv, m in nf.submodels if pipeline.mv_key(mv) == pipeline.RANK_MV]
    if len(models) != 1:
        raise ValueError(f"max_value={pipeline.RANK_MV} 서브모델이 정확히 하나여야 한다")
    net = runner.load_submodel(models[0])
    outputs = measure.run_stimuli(partial(runner.run, net))
    base = measure.measure_outputs(outputs, irs, with_features=False)
    variants = measure.measure_variants(outputs, base["loudness_gain_db"])
    return {"base": base["qtech"], "variants": {k: v["qtech"] for k, v in variants.items()}}, {}


def normal_set(store: Store, half: str) -> list[str]:
    """정상 프로파일(측정 전 고정): 그 쪽 앰프 전용 중 Gate 0 pass 전부. Q_tech로 고르지 않는다."""
    if half not in HALVES:
        raise ValueError(f"half는 {HALVES} 중 하나: {half!r}")
    profiles = pipeline.list_profiles(store)
    pipeline.require_measured(profiles)
    split = pipeline.amp_split(profiles)
    side = split.calibration if half == "calibration" else split.scoring
    return pipeline.gate0_pass_ids(store, profiles, side.profile_ids)


def run_defects(
    store: Store,
    half: str,
    out_dir: Path,
    measure_fn: runner.Measure,
    workers: int = runner.DEFAULT_WORKERS,
    heartbeat_s: float = runner.HEARTBEAT_S,
) -> dict:
    """정상 세트를 고정·저장한 뒤 변형을 측정(out_dir/results, 증분)하고 회귀율을 돌려준다."""
    out_dir = Path(out_dir)
    ids = normal_set(store, half)
    saved_path = out_dir / NORMAL_SET
    want = {"half": half, "profile_ids": ids}
    if saved_path.exists():
        saved = json.loads(saved_path.read_text())
        if saved != want:
            raise ValueError(
                f"정상 세트가 고정 기록({saved_path})과 다르다 — 결과를 본 뒤 바꿀 수 없다. "
                "새 출력 경로를 쓰거나 기록을 직접 지워야 한다"
            )
    else:
        write_json_atomic(saved_path, want)
    by_id = {p.profile_id: p.path for p in pipeline.list_profiles(store)}
    root = pipeline.library_dir(store)
    labels = store.read_state("labels") or {}
    runner.evaluate_batch(
        [by_id[pid] for pid in ids], root, Store(root=out_dir), measure_fn, labels, workers,
        heartbeat_s,
    )  # fmt: skip
    rates = defect_rates(store, out_dir)
    assert rates is not None
    return rates


def defect_rates(store: Store, out_dir: Path) -> dict | None:
    """읽기 시점 회귀율: Q_tech(변형) < Q_tech(원본)(엄격)인 비율. 현재 Q_tech 조정으로 계산.

    선 기준(`line_*`): 종류별 강도 0·1·2에서 그 종류의 지표가 결함 검사 선 이상인 비율과,
    원본이 선에 걸린 개수(정상 오검출). 분모는 잰 프로파일(n_profiles − n_missing)이다.
    """
    saved_path = Path(out_dir) / NORMAL_SET
    if not saved_path.exists():
        return None
    saved = json.loads(saved_path.read_text())
    cal = pipeline.qtech_calibration(store)
    results = Store(root=Path(out_dir))
    hits: dict[str, list[bool]] = {k: [] for k in ("alias", "ring", "gate")}
    line: dict[str, list[bool]] = {v.name: [] for v in defects.VARIANTS}
    kinds = {v.name: v.kind for v in defects.VARIANTS}
    present = [pid for pid in saved["profile_ids"] if results.has_result(pid)]
    base_flagged = 0
    for pid in present:
        r = results.load_scalars(pid)
        q0 = qtech.score(r["base"], cal).log_q
        base_flagged += bool(qtech.defects(r["base"]))
        for name, kind in kinds.items():
            hits[kind].append(qtech.score(r["variants"][name], cal).log_q < q0)
            line[name].append(LINE_METRIC[kind] in qtech.defects(r["variants"][name]))
    flat = [h for hs in hits.values() for h in hs]
    profiles = pipeline.list_profiles(store)

    def rate(h: list[bool]) -> float:
        return sum(h) / len(h) if h else float("nan")

    return {
        "regression_overall": rate(flat),
        **{f"regression_{k}": rate(h) for k, h in hits.items()},
        "n_profiles": len(saved["profile_ids"]),
        "n_tones": pipeline.tone_count(profiles, saved["profile_ids"]),
        "n_variants": len(defects.VARIANTS),
        "n_missing": len(saved["profile_ids"]) - len(present),
        "half": saved["half"],
        **{f"line_{k}": [rate(line[n]) for n, kind in kinds.items() if kind == k] for k in hits},
        "line_base_flagged": base_flagged,
    }


# ---- 숨긴 골든·대리 실측 ----


def _golden_groups(store: Store) -> dict[str, list[str]]:
    return {a.name: [g.profile_id for g in a.goldens] for a in archetypes.load(store)}


def hidden(store: Store, band_weights: np.ndarray) -> dict:
    """실제 골든으로 방식별 숨긴 골든 비율과 추천 검증 상태."""
    lb = recommend.load_library(store, band_weights)
    res = recommend.hidden_golden(lb, _golden_groups(store))
    status = recommend.verdicts(res, store)
    return {m: {**r, "verification": status[m].model_dump(mode="json")} for m, r in res.items()}


def proxy(store: Store, band_weights: np.ndarray) -> dict:
    """대리 실측(골든 아님 — 같은 앰프 모델 형제 캡처라 상한). 집계를 root/PROXY_FILE에 쓴다."""
    lb = recommend.load_library(store, band_weights)
    groups = recommend.proxy_groups(store, lb)
    out = {
        "n_groups": len(groups),
        "group_sizes": sorted(len(v) for v in groups.values()),
        **recommend.hidden_golden(lb, groups),
    }
    write_json_atomic(store.root / PROXY_FILE, out)
    return out


def read_proxy(store: Store) -> dict | None:
    path = store.root / PROXY_FILE
    return json.loads(path.read_text()) if path.exists() else None


# ---- 블라인드 시행 ----


def _blind_path(store: Store, method: str) -> Path:
    if method not in recommend.METHODS:
        raise ValueError(f"방식은 {recommend.METHODS} 중 하나: {method!r}")
    return listening.blind_path(store, method)


def require_trial_inputs(
    store: Store, ts: listening.BlindTrialSet, clip: str | None = None
) -> None:
    """재생·답·채점은 시행을 만들 때의 기준 IR로만 한다 — 기록된 IR이 실제 재생과 같아야 한다.

    DI는 고른 클립(`clip`, 없으면 기본 클립)을 쓴다. 시행에 기록된 클립의 내용이 그 뒤 바뀌었으면
    거부하고, 시행 뒤 추가된 클립은 받는다(재생 기록에는 프로파일과 클립 sha256이 남는다).
    """
    _, ir_sha = render.reference_ir(store)
    if ir_sha != ts.ir_sha256:
        raise ValueError("기준 IR이 시행 생성 뒤 바뀌었다 — `verify blind-make`를 다시 실행할 것")
    path, di_sha = render.di_clip(store, clip)
    if ts.di_clips.get(path.stem, di_sha) != di_sha:
        raise ValueError(
            f"DI 클립 {path.stem!r}이 시행 생성 뒤 바뀌었다 — `verify blind-make`를 다시 실행할 것"
        )


def blind_make(store: Store, method: str, seed: int, band_weights: np.ndarray):
    """자동 검증(숨긴 골든 ≥ 70%, 시행 ≥ 10)을 넘은 방식만 블라인드 시행 10회를 만든다."""
    path = _blind_path(store, method)
    lb = recommend.load_library(store, band_weights)
    auto = recommend.hidden_golden(lb, _golden_groups(store))[method]
    if auto["trials"] < listening.AUTO_MIN_TRIALS or auto["rate"] < listening.AUTO_MIN_RATE:
        raise ValueError(
            f"{method}: 자동 검증 미통과(시행 {auto['trials']}, 비율 {auto['rate']}) — "
            "블라인드 시행은 자동 검증을 넘은 방식만 만든다"
        )
    _, ir_sha = render.reference_ir(store)
    render.di_clip(store)  # 기본 클립이 있어야 한다(없으면 에러)
    di_clips = {n: render.di_clip(store, n)[1] for n in sorted(render.di_clips(store))}
    rankings = {}
    usable, _ = recommend.usable_goldens(lb, _golden_groups(store))
    for name, gids in usable.items():
        if not gids:
            continue
        drop = set(lb.index(gids))
        order, _ = recommend.ranked(
            lb, gids, [i for i in range(len(lb.ids)) if i not in drop], method, eq=False
        )
        for g in gids:
            rankings[(name, g)] = [lb.ids[i] for i in order]
    gains = {}
    for p in pipeline.list_profiles(store):
        gain = p.metadata.get("gain") if p.profile_id in lb.ids else None
        if isinstance(gain, int | float):
            gains[p.profile_id] = float(gain)
    ts = listening.make_blind_trials(
        method, rankings, seed=seed, ir_sha256=ir_sha, di_clips=di_clips, gains=gains
    )
    write_json_atomic(path, ts.model_dump(mode="json"))
    _answers_path(store, method).unlink(missing_ok=True)  # 새 시행에는 이전 답을 쓰지 않는다
    return ts


def _answers_path(store: Store, method: str) -> Path:
    return _blind_path(store, method).with_name(f"blind_{method}_answers.json")


def blind_answers(store: Store, method: str) -> list[str]:
    path = _answers_path(store, method)
    return json.loads(path.read_text()) if path.exists() else []


def blind_answer(store: Store, method: str, trial: int, choice: int, clip: str | None = None):
    """화면에서 시행 하나의 답(보기 0~2)을 순서대로 받는다. 10번째면 채점해 기록한 뒤 저장한다.

    `clip`은 그 답을 고를 때 듣던 DI 클립(없으면 기본 클립).
    """
    ts, done = load_blind(store, method), blind_answers(store, method)
    require_trial_inputs(store, ts, clip)
    if trial != len(done) or not 0 <= choice < len(ts.trials[0].options):
        raise ValueError(f"시행 {trial}/보기 {choice}: 다음 시행은 {len(done)}")
    done = [*done, ts.trials[trial].options[choice]]
    grade = blind_grade(store, method, done, clip) if len(done) == listening.N_TRIALS else None
    write_json_atomic(_answers_path(store, method), done)  # 채점이 실패하면 저장하지 않는다
    return grade


def load_blind(store: Store, method: str) -> listening.BlindTrialSet:
    path = _blind_path(store, method)
    if not path.exists():
        raise FileNotFoundError(f"블라인드 시행 없음 — `nam-map verify blind-make {method}` 먼저")
    try:
        return listening.BlindTrialSet.model_validate_json(path.read_text())
    except ValidationError as e:
        raise ValueError(
            f"블라인드 시행 파일을 읽을 수 없다(클립 선택 이전 형식일 수 있다) — "
            f"`nam-map verify blind-make --method {method}`로 다시 만들 것: {e}"
        ) from e


def blind_grade(
    store: Store, method: str, answers: Sequence[str], clip: str | None = None
) -> listening.BlindGrade:
    ts = load_blind(store, method)
    require_trial_inputs(store, ts, clip)
    grade = listening.grade_blind(ts, answers)
    # 채점은 이 시행 파일에 묶는다 — 시행을 다시 만들면 이전 채점은 추천 검증에서 빠진다
    record = {
        **grade.model_dump(mode="json"),
        "trials_sha256": listening.blind_trials_sha256(store, method),
    }
    listening.append_listening(store, "blind_grade", record)
    return grade


# ---- Q_tech 청취 Spearman ----


def qtech_sample(store: Store, seed: int) -> list[str]:
    scores = pipeline.qtech_scores(store, pipeline.list_profiles(store))
    sample = listening.qtech_listening_sample(
        {p: s[pipeline.RANK_MV].q for p, s in scores.items()}, seed
    )
    _, ir_sha = render.reference_ir(store)
    write_json_atomic(
        store.state_dir / QTECH_SAMPLE, {"seed": seed, "profile_ids": sample, "ir_sha256": ir_sha}
    )
    return sample


def _qtech_sample_file(store: Store) -> dict:
    path = store.state_dir / QTECH_SAMPLE
    if not path.exists():
        raise FileNotFoundError("Q_tech 청취 표본 없음 — `nam-map verify spearman --sample` 먼저")
    return json.loads(path.read_text())


def load_qtech_sample(store: Store) -> list[str]:
    return _qtech_sample_file(store)["profile_ids"]


def require_qtech_sample_input(store: Store) -> str:
    """청취는 표본을 만들 때의 기준 IR로만 한다. 현재 기준 IR sha256을 돌려준다."""
    _, ir_sha = render.reference_ir(store)
    if _qtech_sample_file(store).get("ir_sha256") != ir_sha:
        raise ValueError(
            "기준 IR이 표본 생성 뒤 바뀌었다(또는 기록이 없다) — "
            "`verify spearman --sample`을 다시 실행할 것"
        )
    return ir_sha


def qtech_spearman(store: Store, ranks: Sequence[int]) -> float:
    """사용자 순위(1 = 최고, 표본 순서) ↔ Q_tech Spearman. 순위는 부호를 뒤집어 방향을 맞춘다."""
    sample = load_qtech_sample(store)
    ir_sha = require_qtech_sample_input(store)
    if sorted(ranks) != list(range(1, len(sample) + 1)):
        raise ValueError(f"순위는 1~{len(sample)}의 순열이어야 한다: {list(ranks)}")
    scores = pipeline.qtech_scores(store, pipeline.list_profiles(store))
    q = [scores[p][pipeline.RANK_MV].q for p in sample]
    rho = listening.spearman(q, [-r for r in ranks])
    listening.append_listening(
        store, "qtech_spearman", {"rho": rho, "n": len(sample), "ir_sha256": ir_sha}
    )
    return rho


def listening_summary(store: Store) -> dict:
    """리포트용 청취 결과 집계(최신)."""
    recs = store.read_state("listening") or []
    blind = {r["method"]: r["n_correct"] for r in recs if r["kind"] == "blind_grade"}
    rho = [r["rho"] for r in recs if r["kind"] == "qtech_spearman"]
    return {
        "blind_n_correct": blind,
        "qtech_spearman": rho[-1] if rho else None,
        "gate0_decisions": len(pipeline.gate0_decisions(store)),
    }
