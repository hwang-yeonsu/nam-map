"""추천(계획 3.7, C1/U3/U8): 방식별 거리 오름차순 상위 5 + Q_tech·백분위·거리 분해·ΔEQ.

- 라이브러리 = 포함된 앰프 전용 중 Gate 0 pass(needs_review 제외)이고 결함 검사를 통과한 것,
  max_value=1.0 특징.
- 후보 풀 = 라이브러리 − 그 아키타입의 기준 골든. 골든이 없으면 GoldenRequired.
- 숨긴 골든: 골든 ≥ 2인 묶음에서 골든마다 한 번씩 숨긴다(leave-one-out). 숨긴 것은 풀에 남는다.
- 대리 실측: 같은 gear_make+gear_model 캡처 ≥ 3인 묶음 — 대부분 한 톤의 형제라 상한이다.
"""

import hashlib
import json
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from nam_map import archetypes, listening, matching, pipeline
from nam_map.models import Recommendation, VerificationResult
from nam_map.store import Store

METHODS = ("baseline", "high_dim")
TOP_K = listening.TOP_K
PROXY_MIN = 3


class GoldenRequired(Exception):
    """아키타입에 골든이 없어 추천할 수 없다."""


@dataclass(frozen=True)
class Library:
    ids: list[str]
    high: np.ndarray
    base: np.ndarray
    q: np.ndarray  # Q_tech(max_value=1.0), ids 순서
    space: matching.Space

    def index(self, ids: Sequence[str]) -> list[int]:
        pos = {p: i for i, p in enumerate(self.ids)}
        missing = [p for p in ids if p not in pos]
        if missing:
            raise ValueError(
                "라이브러리(포함된 앰프 전용, Gate 0 pass, 결함 검사 통과, 측정됨) 밖 프로파일: "
                f"{missing}"
            )
        return [pos[p] for p in ids]


def load_library(store: Store, band_weights: np.ndarray) -> Library:
    profiles = pipeline.list_profiles(store)
    scores = pipeline.qtech_scores(store, profiles)
    defects = pipeline.qtech_defects(store, profiles)
    ids = sorted(p for p in scores if not defects[p])
    feats = [pipeline.rank_measurement(store, p)["features"] for p in ids]
    high = np.array([f["high_dim"] for f in feats], dtype=np.float64)
    base = np.array([f["baseline"] for f in feats], dtype=np.float64)
    q = np.array([scores[p][pipeline.RANK_MV].q for p in ids])
    return Library(ids, high, base, q, matching.Space.fit(high, base, band_weights))


def ranked(
    lb: Library, golden_ids: Sequence[str], pool: Sequence[int], method: str, eq: bool = True
):
    """풀(라이브러리 인덱스)의 순위: (인덱스 순서 — 앞 TOP_K는 정확, [(D, 분해, ΔEQ)] × TOP_K).

    기준선 방식의 ΔEQ는 고차원 선형 블록에서 푼다. eq=False면 기준선 ΔEQ를 생략한다(검증용).
    """
    gi = lb.index(golden_ids)
    pool = np.asarray(pool)
    if method == "baseline":
        d = [lb.space.baseline(lb.base[i], lb.base[gi]) for i in pool]
        order = sorted(range(len(pool)), key=lambda j: (d[j][0], lb.ids[pool[j]]))
        top = [
            (*d[j], lb.space.high(lb.high[pool[j]], lb.high[gi])[2] if eq else [])
            for j in order[:TOP_K]
        ]
        return pool[order], top
    if method == "high_dim":
        order, top = lb.space.top_high(lb.high[pool], lb.high[gi], TOP_K)
        return pool[order], top
    raise ValueError(f"알 수 없는 방식: {method}")


def recommend(store: Store, name: str, band_weights: np.ndarray) -> dict:
    a = archetypes.get(store, name)
    if not a.goldens:
        raise GoldenRequired(f"골든 캡처 지정 필요: {name}")
    lb = load_library(store, band_weights)
    golden_ids = [g.profile_id for g in a.goldens]
    lb.index(golden_ids)  # 골든도 라이브러리 안이어야 한다(Gate 0 pass)
    pool = [i for i, p in enumerate(lb.ids) if p not in set(golden_ids)]
    groups = {x.name: [g.profile_id for g in x.goldens] for x in archetypes.load(store)}
    status = verdicts(hidden_golden(lb, groups), store)
    methods = {}
    for method in METHODS:
        order, top = ranked(lb, golden_ids, pool, method)
        recs = [
            Recommendation(
                archetype=name,
                method=method,
                rank=r + 1,
                profile_id=lb.ids[i],
                distance=d,
                distance_breakdown=br,
                q_tech=float(lb.q[i]),
                q_tech_percentile=float(100 * np.mean(lb.q <= lb.q[i])),
                delta_eq=eq,
            )
            for r, (i, (d, br, eq)) in enumerate(zip(order[:TOP_K], top, strict=True))
        ]
        methods[method] = {"top5": recs, "verification": status[method]}
    return {"archetype": name, "reference_goldens": golden_ids, "methods": methods}


_HIDDEN_CACHE: dict[str, dict[str, dict]] = {}  # 프로세스 안에서만 유지(입력 해시 → 결과)
_HIDDEN_CACHE_MAX = 8
_HIDDEN_LOCK = threading.Lock()


def _hidden_key(lb: Library, groups: Mapping[str, Sequence[str]]) -> str:
    """결과를 정하는 입력 전부: 라이브러리 특징·대역 가중(prec_lin_w에 들어 있다)·골든 묶음."""
    h = hashlib.sha256()
    for a in (lb.high, lb.base, lb.space.prec_lin_w):
        h.update(np.ascontiguousarray(a).tobytes())
    h.update(json.dumps([lb.ids, {k: list(v) for k, v in groups.items()}]).encode())
    return h.hexdigest()


def hidden_golden(lb: Library, groups: Mapping[str, Sequence[str]]) -> dict[str, dict]:
    """방식별 {"trials", "hits", "rate", "dropped_goldens"}. 입력이 같으면 다시 계산하지 않는다."""
    key = _hidden_key(lb, groups)
    with _HIDDEN_LOCK:  # ThreadingHTTPServer: 같은 계산 중복·퇴출 경쟁을 막는다
        if key not in _HIDDEN_CACHE:
            if len(_HIDDEN_CACHE) >= _HIDDEN_CACHE_MAX:
                _HIDDEN_CACHE.pop(next(iter(_HIDDEN_CACHE)))
            _HIDDEN_CACHE[key] = _hidden_golden(lb, groups)
        return {m: dict(r) for m, r in _HIDDEN_CACHE[key].items()}


def usable_goldens(
    lb: Library, groups: Mapping[str, Sequence[str]]
) -> tuple[dict[str, list[str]], int]:
    """지정 뒤 라이브러리에서 빠진 골든(재라벨·Gate 0 결정·재조정·결함 검사)을 뺀 묶음과 뺀 개수.

    한 아키타입의 낡은 골든이 다른 아키타입의 검증·시행 생성까지 멈추지 않게 하려는 것이다.
    (그 아키타입 자신의 추천은 `Library.index`가 에러로 멈춘다.)
    """
    known = set(lb.ids)
    valid = {k: [g for g in v if g in known] for k, v in groups.items()}
    dropped = sum(len(v) for v in groups.values()) - sum(len(v) for v in valid.values())
    return valid, dropped


def _hidden_golden(lb: Library, groups: Mapping[str, Sequence[str]]) -> dict[str, dict]:
    """골든 < 2인 묶음은 건너뛴다. 낡은 골든은 시행에서 빼고 개수를 남긴다(`usable_goldens`)."""
    valid, dropped = usable_goldens(lb, groups)
    out = {}
    for method in METHODS:
        hits = []
        for gids in valid.values():
            if len(gids) < 2:
                continue
            for g in gids:
                rest = [x for x in gids if x != g]
                drop = set(lb.index(rest))
                pool = [i for i in range(len(lb.ids)) if i not in drop]
                order, _ = ranked(lb, rest, pool, method, eq=False)
                hits.append(lb.ids.index(g) in order[:TOP_K])
        out[method] = {
            "trials": len(hits),
            "hits": sum(hits),
            "rate": sum(hits) / len(hits) if hits else float("nan"),
            "dropped_goldens": dropped,
        }
    return out


def proxy_groups(store: Store, lb: Library) -> dict[str, list[str]]:
    """대리 아키타입: 라이브러리에서 gear_make+gear_model 캡처가 PROXY_MIN개 이상인 묶음."""
    ids = set(lb.ids)
    groups: dict[str, list[str]] = {}
    for p in pipeline.list_profiles(store):
        if p.profile_id in ids:
            m = p.metadata
            key = f"{m.get('gear_make', '')} {m.get('gear_model', '')}".strip()
            groups.setdefault(key, []).append(p.profile_id)
    return {k: sorted(v) for k, v in sorted(groups.items()) if len(v) >= PROXY_MIN}


def _blind_passes(store: Store, method: str) -> int | None:
    """현재 시행 파일에 대한 마지막 채점의 정답 수. 다른 시행·지문 없는 옛 기록은 무시한다."""
    current = listening.blind_trials_sha256(store, method)
    grades = [
        r
        for r in store.read_state("listening") or []
        if r["kind"] == "blind_grade"
        and r["method"] == method
        and current is not None
        and r.get("trials_sha256") == current
    ]
    return grades[-1]["n_correct"] if grades else None


def verdicts(hidden: Mapping[str, dict], store: Store) -> dict[str, VerificationResult]:
    return {
        m: listening.recommendation_verdict(
            0.0 if r["trials"] == 0 else r["rate"],
            r["trials"],
            _blind_passes(store, m),
            method=m,
        )
        for m, r in hidden.items()
    }
