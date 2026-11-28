"""청취 절차(계획 3.7, U8, U9): 블라인드 시행 생성·채점, Spearman, Q_tech 청취 표본, 추천 합격 판정.

계획은 이 기능을 `verify.py`에 두었으나, 동시 작업 충돌을 피하려 이 모듈로 나눴다.
"""

import hashlib
import random
import re
from collections.abc import Mapping, Sequence
from math import isfinite
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from scipy.stats import spearmanr

from nam_map.models import Sha256, VerificationResult, VerificationStatus
from nam_map.store import STATE_LOCK, Store

N_TRIALS = 10
PASS_MIN = 7  # 블라인드 합격: 10회 중 7회 이상 추천을 고름
TOP_K = 5
N_CONTROLS = 2
AUTO_MIN_RATE = 0.7
AUTO_MIN_TRIALS = 10
SAMPLE_PER_QUINTILE = 3
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_hashes = TypeAdapter(list[Sha256])


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class BlindTrial(_Frozen):
    """보기 3개 중 기준 골든과 가장 닮은 것을 고르는 시행. 정답 = `recommendation`."""

    archetype: str
    golden: Sha256  # 먼저 들려주는 기준 골든 X
    recommendation: Sha256
    options: list[Sha256] = Field(min_length=3, max_length=3)  # 섞은 순서 그대로 보여준다
    # 난이도 진단(U9). 순위는 골든을 뺀 후보 풀 기준(1부터), options 순서
    control_ranks: list[int] = Field(min_length=N_CONTROLS, max_length=N_CONTROLS)
    gain_diffs: list[float] | None  # options 순서로 (보기 gain − 골든 gain). gain을 안 주면 None


class BlindTrialSet(_Frozen):
    method: str
    seed: int
    ir_sha256: Sha256
    # 시행을 만들 때 고를 수 있던 DI 클립: 이름 → sha256. 이 클립들은 내용이 바뀌면 재생을 거부한다
    di_clips: dict[str, Sha256] = Field(min_length=1)
    trials: list[BlindTrial] = Field(min_length=N_TRIALS, max_length=N_TRIALS)


class BlindGrade(_Frozen):
    method: str
    seed: int
    ir_sha256: Sha256
    di_clips: dict[str, Sha256]
    correct: list[bool]
    n_correct: int
    passed: bool


def make_blind_trials(
    method: str,
    rankings: Mapping[tuple[str, str], Sequence[str]],
    *,
    seed: int,
    ir_sha256: str,
    di_clips: Mapping[str, str],
    gains: Mapping[str, float] | None = None,
) -> BlindTrialSet:
    """블라인드 시행 10회를 만든다.

    `rankings`: (아키타입, 골든 hash) → 그 방식의 전체 후보 순위(가까운 순). 키 집합이 곧
    골든 있는 쌍 전체이며, 정렬한 쌍 순서로 라운드로빈한다. 각 순위에서 그 아키타입의 골든은
    모두 뺀다(U8: 기준 골든은 추천 풀 밖). 뺀 풀의 1위가 추천, 6위 이후에서 균등 무작위로
    대조 2개를 고른다. 그래서 뺀 뒤 후보가 7개 이상이어야 한다.
    `gains`: profile hash → 메타데이터 gain. 주면 시행에 쓰인 모든 hash가 있어야 한다.
    """
    if not rankings:
        raise ValueError("골든 있는 (아키타입, 골든) 쌍이 없다 — 골든 지정 필요")
    goldens: dict[str, set[str]] = {}
    for (archetype, golden), ranking in rankings.items():
        _hashes.validate_python([golden, *ranking])
        if len(set(ranking)) != len(ranking):
            raise ValueError(f"순위에 중복 hash가 있다: ({archetype}, {golden})")
        goldens.setdefault(archetype, set()).add(golden)
    pairs = sorted(rankings)
    pools = {pair: [p for p in rankings[pair] if p not in goldens[pair[0]]] for pair in pairs}
    for pair, pool in pools.items():
        if len(pool) < TOP_K + N_CONTROLS:
            raise ValueError(
                f"골든을 뺀 후보가 {len(pool)}개 — {TOP_K + N_CONTROLS}개 이상 필요: {pair}"
            )

    rng = random.Random(seed)
    trials = []
    for i in range(N_TRIALS):
        archetype, golden = pair = pairs[i % len(pairs)]
        pool = pools[pair]
        options = [pool[0], *rng.sample(pool[TOP_K:], N_CONTROLS)]
        rng.shuffle(options)
        gain_diffs = None
        if gains is not None:
            missing = [p for p in (golden, *options) if p not in gains]
            if missing:
                raise ValueError(f"gain 메타데이터 없음: {missing}")
            gain_diffs = [gains[o] - gains[golden] for o in options]
        trials.append(
            BlindTrial(
                archetype=archetype,
                golden=golden,
                recommendation=pool[0],
                options=options,
                control_ranks=[pool.index(o) + 1 for o in options if o != pool[0]],
                gain_diffs=gain_diffs,
            )
        )
    return BlindTrialSet(
        method=method, seed=seed, ir_sha256=ir_sha256, di_clips=dict(di_clips), trials=trials
    )


def grade_blind(trial_set: BlindTrialSet, answers: Sequence[str]) -> BlindGrade:
    """`answers[i]` = i번째 시행에서 고른 보기의 hash. 정답 수 ≥ 7이면 그 방식은 통과."""
    if len(answers) != N_TRIALS:
        raise ValueError(f"답은 정확히 {N_TRIALS}개여야 한다: {len(answers)}개")
    for i, (t, a) in enumerate(zip(trial_set.trials, answers, strict=True)):
        if a not in t.options:
            raise ValueError(f"시행 {i}: 보기에 없는 답 {a!r}")
    correct = [a == t.recommendation for t, a in zip(trial_set.trials, answers, strict=True)]
    return BlindGrade(
        method=trial_set.method,
        seed=trial_set.seed,
        ir_sha256=trial_set.ir_sha256,
        di_clips=trial_set.di_clips,
        correct=correct,
        n_correct=sum(correct),
        passed=sum(correct) >= PASS_MIN,
    )


def spearman(a: Sequence[float], b: Sequence[float]) -> float:
    """Spearman 순위상관. 방향은 호출자가 맞춘다: Q_tech(높을수록 좋음)와 비교할 사용자 값도
    높을수록 좋아야 한다. 사용자 순위(1 = 최고)를 그대로 넣으면 완전 일치가 −1이 된다.
    """
    if len(a) != len(b):
        raise ValueError(f"길이가 다르다: {len(a)} ≠ {len(b)}")
    if len(a) < 2:
        raise ValueError(f"값이 2개 이상 필요하다: {len(a)}개")
    if not all(isfinite(x) for x in (*a, *b)):
        raise ValueError("유한하지 않은 값이 있다")
    if len(set(a)) == 1 or len(set(b)) == 1:
        raise ValueError("한쪽이 상수라 순위상관이 정의되지 않는다")
    return float(spearmanr(a, b).statistic)


def qtech_listening_sample(qtech_by_hash: Mapping[str, float], seed: int) -> list[str]:
    """Q_tech 5분위에서 3개씩 15개를 시드 고정으로 뽑아 섞는다(#24).

    분위는 (Q_tech, hash) 정렬 후 크기 차이 ≤ 1로 5등분한다.
    """
    need = 5 * SAMPLE_PER_QUINTILE
    if len(qtech_by_hash) < need:
        raise ValueError(f"프로파일이 {len(qtech_by_hash)}개 — {need}개 이상 필요")
    bad = [p for p, q in qtech_by_hash.items() if not isfinite(q)]
    if bad:
        raise ValueError(f"Q_tech가 유한하지 않다: {bad}")
    order = sorted(qtech_by_hash, key=lambda p: (qtech_by_hash[p], p))
    rng = random.Random(seed)
    sample = [
        p
        for chunk in np.array_split(np.array(order), 5)
        for p in rng.sample(chunk.tolist(), SAMPLE_PER_QUINTILE)
    ]
    rng.shuffle(sample)  # 분위 순서로 들려주면 청취 순위가 오염된다
    return sample


def recommendation_verdict(
    auto_rate: float, auto_trials: int, blind_passes: int | None, *, method: str
) -> VerificationResult:
    """방식 하나의 추천 검증. 합격 = 숨긴 골든 ≥ 70%(시행 ≥ 10) ∧ 블라인드 ≥ 7/10.

    `auto_rate`는 0~1 비율. `blind_passes`(블라인드 정답 수)가 None이면 청취 전이라
    미검증(사용자 필요).
    """
    if not 0.0 <= auto_rate <= 1.0:
        raise ValueError(f"auto_rate는 0~1 비율이어야 한다: {auto_rate}")
    if auto_trials < 0:
        raise ValueError(f"auto_trials는 0 이상이어야 한다: {auto_trials}")
    if blind_passes is not None and not 0 <= blind_passes <= N_TRIALS:
        raise ValueError(f"blind_passes는 0~{N_TRIALS}이어야 한다: {blind_passes}")

    def result(status: VerificationStatus, detail: str) -> VerificationResult:
        return VerificationResult(name=method, status=status, detail=detail)

    if auto_trials < AUTO_MIN_TRIALS:
        return result(
            VerificationStatus.NEEDS_USER,
            f"판정 불가: 숨긴 골든 시행 {auto_trials}회 < {AUTO_MIN_TRIALS}회 — 골든 추가 필요",
        )
    auto = f"자동 {auto_rate:.0%}({auto_trials}회)"
    if auto_rate < AUTO_MIN_RATE:
        return result(VerificationStatus.FAILED, f"검증 미통과: {auto} < 70%")
    if blind_passes is None:
        return result(VerificationStatus.NEEDS_USER, f"{auto} 통과, 블라인드 청취 필요")
    blind = f"블라인드 {blind_passes}/{N_TRIALS}"
    if blind_passes < PASS_MIN:
        return result(VerificationStatus.FAILED, f"검증 미통과: {auto}, {blind} < {PASS_MIN}")
    return result(VerificationStatus.PASSED, f"통과: {auto}, {blind}")


def blind_path(store: Store, method: str) -> Path:
    return store.state_dir / f"blind_{method}.json"


def blind_trials_sha256(store: Store, method: str) -> str | None:
    """현재 블라인드 시행 파일의 지문. 시행이 없으면 None. 채점 기록은 이 지문에 묶인다."""
    path = blind_path(store, method)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def append_listening(store: Store, kind: str, record: Mapping[str, Any]) -> None:
    """state `listening.json`(목록)에 `{"kind": kind, **record}`를 덧붙인다. ir_sha256 필수."""
    sha = record.get("ir_sha256")
    if not (isinstance(sha, str) and _SHA256.match(sha)):
        raise ValueError(f"listening 기록에는 유효한 ir_sha256이 필요하다: {sha!r}")
    if not kind:
        raise ValueError("kind가 비어 있다")
    with STATE_LOCK:
        store.write_state(
            "listening", [*(store.read_state("listening") or []), {"kind": kind, **record}]
        )
