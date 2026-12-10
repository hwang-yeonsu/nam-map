"""요구사항 기준 추천(2026-11-30 사용자 정의): 아키타입에 가까운 순서로 캡처를 세운다.

서열 = 의미 등급 → 소리 점수.
- 의미 등급: 에이전트가 캡처 이름·회로 계보를 해석(검색 포함)해 단 태그. state `tags.json`에
  판정 결과만 둔다: `{profile_id: {"label": 보이는 이름, "tags": [{"archetype", "tier", "why"}]}}`.
  한 캡처가 여러 아키타입에 있어도 된다.
- 소리 점수: 그 아키타입 특징(`Archetype.signature`) 항목의, 후보 안 백분위 평균.
  시드 여섯 개의 아키타입 특징은 설계서 §4.3에서 측정값으로 가를 수 있는 것에서 시작했다
  (2026-12-02·12-09 검정으로 고친 것은 `archetypes._SEED_SIGNATURES` 주석).
골든은 계산에 쓰지 않는다 — 서열에서 귀로 확인한 캡처의 표시이고 목록에서 빠지지 않는다.
결함 검사에 걸린 캡처는 순위와 점수 없이 끝에 둔다.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from scipy import stats

from nam_map import archetypes, dsp, features, pipeline
from nam_map.models import Archetype, Sha256, Term
from nam_map.store import Store

TAGS = "tags"  # state 파일 이름
TIERS = ("핵심", "계열", "약함")  # 기준 회로 그 자체 / 근거 있는 계보 / 이름·소리 중 일부만 맞음
_IX = {name: i for i, name in enumerate(features.NAMES)}
_LEVELS = (-30, -20, -10, -3)
_SIGN = {"high": 1.0, "low": -1.0}  # 맞는 쪽이 큰 백분위가 되게
_SHAPE_REF_HZ = (100.0, 6000.0)  # 음량이 아니라 모양만 보려고 이 대역 평균을 뺀다
_BANDS_HZ = {
    "low": (60.0, 150.0),
    "lowmid": (300.0, 630.0),
    "mid750": (620.0, 1000.0),
    "upmid": (1500.0, 3400.0),
    "bite": (2500.0, 4300.0),
    "air": (6000.0, 11500.0),
}
_EDGES = dsp.erb_band_edges()
_CENTERS = np.sqrt(_EDGES[:-1] * _EDGES[1:])


class Tag(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)  # 모르는 키는 조용히 버리지 않는다
    archetype: str
    tier: Literal["핵심", "계열", "약함"]
    why: str


class CaptureTags(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    label: str = Field(min_length=1)
    tags: list[Tag]

    @model_validator(mode="after")
    def _one_tag_per_archetype(self) -> "CaptureTags":
        names = [t.archetype for t in self.tags]
        if len(set(names)) != len(names):  # 줄이 둘이 되고 점수 모집단이 부푼다
            raise ValueError(f"한 캡처에 같은 아키타입 태그가 둘 이상이다: {sorted(names)}")
        return self


_TAGS = TypeAdapter(dict[Sha256, CaptureTags])


@dataclass(frozen=True)
class Ranked:
    rank: int | None  # 결함 검사에 걸리면 None
    profile_id: str
    label: str
    tier: str
    why: str
    fit: float | None  # 0~100. 결함 캡처와 아키타입 특징 없는 아키타입은 None
    # 아키타입 특징 항목마다 후보 내 백분위(반올림 전, fit = 평균). 점수 없으면 ()
    term_pct: tuple[float, ...]
    defects: tuple[str, ...]
    golden: bool


@dataclass(frozen=True)
class Ranking:
    archetype: str
    terms: tuple[str, ...]  # 점수에 쓴 아키타입 특징 항목
    rows: list[Ranked]  # 순위순, 결함 캡처는 끝
    stale: int  # 라이브러리에서 빠져 건너뛴 태그 수


@dataclass(frozen=True)
class Strip:
    label: str
    descriptor: str
    values: dict[str, float]  # 프로파일 → Metric × 방향(클수록 잘 맞음)
    core_lead: float | None  # 핵심이 태그 없음보다 클 확률(%, 같으면 반). 한쪽이 비면 None


@dataclass(frozen=True)
class Spread:
    tiers: dict[str, str | None]  # 결함 없는 Gate 0 통과 캡처 → 이 아키타입 등급(태그 없음 None)
    strips: list[Strip]  # 아키타입 특징 항목마다
    nowhere: frozenset[str]  # 태그 없음 중 어느 아키타입에도 태그가 없는 캡처


def _power_db(db: np.ndarray) -> float:
    return float(10 * np.log10(np.sum(10 ** (db / 10))))


def _band(shape: np.ndarray, lo: float, hi: float) -> float:
    return float(shape[(_CENTERS >= lo) & (_CENTERS <= hi)].mean())


def descriptors(high_dim: Sequence[float]) -> dict[str, float]:
    """feature 96개에서 아키타입 특징이 쓰는 Metric을 계산한다."""
    f = np.asarray(high_dim, dtype=np.float64)
    if f.shape != (len(features.NAMES),) or not np.all(np.isfinite(f)):
        raise ValueError(f"descriptors: 유한한 {len(features.NAMES)}차원 특징이어야 한다")
    out = {}
    for lv in _LEVELS:
        h = np.array([f[_IX[f"harm_{lv}dB_h{k}"]] for k in features.HARM_ORDERS])
        out[f"thd{lv}"] = _power_db(h)
        if lv in (-20, -10):
            out[f"even_odd{lv}"] = _power_db(h[0::2]) - _power_db(h[1::2])  # H2,4,.. − H3,5,..
    out["thd_max"] = max(out[f"thd{lv}"] for lv in _LEVELS)
    out["drive_slope"] = out["thd-10"] - out["thd-30"]  # 세게 칠수록 왜곡이 느는 정도
    out["even_odd_avg"] = (out["even_odd-20"] + out["even_odd-10"]) / 2
    out["palm_low"] = float(f[_IX["dyn_60-250Hz_palm_decay_log10tau"]])
    out["palm_upmid"] = float(f[_IX["dyn_1000-4000Hz_palm_decay_log10tau"]])
    out["palm_high"] = float(f[_IX["dyn_4000-12000Hz_palm_decay_log10tau"]])
    # 1 dB 세게 칠 때 소리 중심(스펙트럼 중심)이 바뀌는 %. 음수면 세게 칠수록 어두워진다
    out["touch_chord"] = 100 * (2 ** float(f[_IX["touch_chord_centroid_shift"]]) - 1)
    lin = f[features.BLOCKS["lin"]]
    shape = lin - _band(lin, *_SHAPE_REF_HZ)
    return out | {name: _band(shape, lo, hi) for name, (lo, hi) in _BANDS_HZ.items()}


DESCRIPTORS = tuple(descriptors([0.0] * len(features.NAMES)))  # 아키타입 특징이 가리킬 수 있는 이름
_TERMS = TypeAdapter(list[Term])


def set_signature(store: Store, name: str, data: Any) -> None:
    """아키타입의 아키타입 특징을 통째로 바꾼다. `[]`이면 소리 점수 없이 등급·이름순이 된다."""
    terms = _TERMS.validate_python(data)
    for t in terms:
        if t.descriptor not in DESCRIPTORS:
            raise ValueError(f"없는 Metric: {t.descriptor!r} (있는 것: {list(DESCRIPTORS)})")
    archetypes.set_signature(store, name, terms)


def load_tags(store: Store) -> dict[str, CaptureTags]:
    raw = store.read_state(TAGS)
    if raw is not None and not isinstance(raw, dict):  # 빈 목록도 틀린 파일이다
        raise ValueError(f"{TAGS}.json은 프로파일 → 태그의 객체여야 한다")
    return _TAGS.validate_python(raw or {})


def _candidates(
    store: Store, known: Mapping[str, Any]
) -> tuple[dict[str, list[tuple[str, CaptureTags, Tag]]], dict[str, int]]:
    """(아키타입 → 라이브러리 안 후보, 아키타입 → 라이브러리에서 빠져 건너뛴 태그 수)."""
    names = [a.name for a in archetypes.load(store)]
    found: dict[str, list] = {n: [] for n in names}
    stale = dict.fromkeys(names, 0)
    for pid, capture in load_tags(store).items():
        for tag in capture.tags:
            if tag.archetype not in found:
                raise ValueError(f"{TAGS}.json의 아키타입이 없다: {tag.archetype}")
            if pid in known:
                found[tag.archetype].append((pid, capture, tag))
            else:
                stale[tag.archetype] += 1
    return found, stale


def _signature(a: Archetype) -> list[Term]:
    if unknown := [t.descriptor for t in a.signature if t.descriptor not in DESCRIPTORS]:
        raise ValueError(f"{a.name} 아키타입 특징의 없는 Metric: {', '.join(map(repr, unknown))}")
    return list(a.signature)


def _descriptors(store: Store, pid: str) -> dict[str, float]:
    return descriptors(pipeline.rank_measurement(store, pid)["features"]["high_dim"])


def counts(store: Store, defects: Mapping[str, Sequence[str]]) -> dict[str, int]:
    """아키타입마다 후보 수(결함 캡처 포함, 라이브러리에서 빠진 것 제외)."""
    return {name: len(c) for name, c in _candidates(store, defects)[0].items()}


def rank(store: Store, name: str, defects: Mapping[str, Sequence[str]]) -> Ranking:
    """`defects` = Gate 0를 통과한 프로파일 → 걸린 결함 지표(`pipeline.qtech_defects`)."""
    a = archetypes.get(store, name)
    goldens = {g.profile_id for g in a.goldens}
    found, stale = _candidates(store, defects)
    sound = [c for c in found[name] if not defects[c[0]]]
    terms = _signature(a)
    fit: dict[str, float | None] = {pid: None for pid, _, _ in sound}
    term_pct: dict[str, tuple[float, ...]] = {}
    if terms and sound:
        desc = [_descriptors(store, pid) for pid, _, _ in sound]
        pct = np.array(  # (항목, 후보)
            [
                100 * stats.rankdata([d[t.descriptor] * _SIGN[t.prefer] for d in desc]) / len(desc)
                for t in terms
            ]
        )
        pids = [pid for pid, _, _ in sound]
        fit = {pid: round(float(x), 1) for pid, x in zip(pids, pct.mean(axis=0), strict=True)}
        cols = zip(pids, pct.T, strict=True)
        # 자릿수는 화면이 정한다
        term_pct = {pid: tuple(float(x) for x in col) for pid, col in cols}

    def row(rank_: int | None, pid: str, capture: CaptureTags, tag: Tag) -> Ranked:
        return Ranked(
            rank=rank_,
            profile_id=pid,
            label=capture.label,
            tier=tag.tier,
            why=tag.why,
            fit=fit.get(pid),
            term_pct=term_pct.get(pid, ()),
            defects=tuple(defects[pid]),
            golden=pid in goldens,
        )

    def by_label(c: tuple[str, CaptureTags, Tag]) -> tuple[str, str]:
        return c[1].label, c[0]

    # 등급 → 점수 → 이름(같은 점수의 순서를 고정한다)
    ordered = sorted(
        sound, key=lambda c: (TIERS.index(c[2].tier), -(fit[c[0]] or 0.0), *by_label(c))
    )
    flagged = sorted((c for c in found[name] if defects[c[0]]), key=by_label)
    rows = [row(i, *c) for i, c in enumerate(ordered, 1)] + [row(None, *c) for c in flagged]
    return Ranking(
        archetype=name, terms=tuple(t.label for t in terms), rows=rows, stale=stale[name]
    )


def spread(store: Store, name: str, defects: Mapping[str, Sequence[str]]) -> Spread:
    """아키타입 특징 항목마다 결함 없는 Gate 0 통과 캡처 전부의 값과 이 아키타입 등급(띠 그림)."""
    terms = _signature(archetypes.get(store, name))
    found = _candidates(store, defects)[0]
    tier = {pid: tag.tier for pid, _, tag in found[name]}
    tagged = {pid for c in found.values() for pid, _, _ in c}
    tiers: dict[str, str | None] = {
        pid: tier.get(pid) for pid in sorted(defects) if not defects[pid]
    }
    desc = {pid: _descriptors(store, pid) for pid in tiers} if terms else {}
    strips = []
    for t in terms:
        values = {pid: d[t.descriptor] * _SIGN[t.prefer] for pid, d in desc.items()}
        core = [v for pid, v in values.items() if tiers[pid] == "핵심"]
        none = [v for pid, v in values.items() if tiers[pid] is None]
        lead = None
        if core and none:
            diff = np.subtract.outer(core, none)
            lead = float(100 * (np.sum(diff > 0) + 0.5 * np.sum(diff == 0)) / diff.size)
        strips.append(Strip(t.label, t.descriptor, values, lead))
    return Spread(tiers, strips, frozenset(pid for pid in tiers if pid not in tagged))


@dataclass(frozen=True)
class Ridges:
    everyone: list[float]  # 결함 없는 Gate 0 통과 캡처 전부
    rows: dict[str, list[float]]  # 아키타입(순서 그대로) → 고른 등급의 태그가 있는 캡처
    untagged: list[float]  # 태그가 하나도 없는 캡처


def ridges(
    store: Store, defects: Mapping[str, Sequence[str]], descriptor: str, tiers: Sequence[str]
) -> Ridges:
    """리지라인 재료: 한 Metric의 분포를 전체·아키타입별·태그 없음으로 나눈다(서열과 무관)."""
    if descriptor not in DESCRIPTORS:
        raise ValueError(f"없는 Metric: {descriptor!r} (있는 것: {list(DESCRIPTORS)})")
    if not tiers or not set(tiers) <= set(TIERS):
        raise ValueError(f"등급은 {TIERS} 중 하나 이상이어야 한다: {list(tiers)}")
    value = {
        pid: _descriptors(store, pid)[descriptor] for pid in sorted(defects) if not defects[pid]
    }
    found = _candidates(store, defects)[0]
    tagged = {pid for c in found.values() for pid, _, _ in c}
    return Ridges(
        everyone=list(value.values()),
        rows={
            name: [value[pid] for pid, _, tag in c if pid in value and tag.tier in tiers]
            for name, c in found.items()
        },
        untagged=[v for pid, v in value.items() if pid not in tagged],
    )


def import_tags(
    store: Store, data: Any, defects: Mapping[str, Sequence[str]], merge: bool = False
) -> int:
    """태그 state를 통째로 바꾼다(`merge`면 준 캡처만 바꾼다). 준 캡처 수를 돌려준다.

    틀린 곳이 있으면 아무것도 쓰지 않는다.
    """
    if not isinstance(data, dict):
        raise ValueError(f"{TAGS}: 프로파일 → 태그의 객체여야 한다")
    tags = _TAGS.validate_python(data)
    names = {a.name for a in archetypes.load(store)}
    for capture in tags.values():
        for tag in capture.tags:
            if tag.archetype not in names:
                raise ValueError(f"{TAGS}: 아키타입이 없다: {tag.archetype}")
    missing = sorted(pid[:12] for pid in tags if pid not in defects)
    if missing:
        raise ValueError(f"{TAGS}: 라이브러리에 없는 프로파일: {missing}")
    kept: dict[str, CaptureTags] = {}
    if merge:
        try:
            kept = load_tags(store)
        except ValueError as e:
            hint = "--merge 없이 전체를 다시 넣어야 한다"
            raise ValueError(f"기존 {TAGS}.json이 틀렸다 — {hint}: {e}") from e
    store.write_state(TAGS, _TAGS.dump_python({**kept, **tags}, mode="json"))
    return len(tags)


class _ToneFile(BaseModel):
    title: str  # tone.json의 나머지 키(TONE3000 톤 상세)는 쓰지 않는다


_MODEL_NAMES = TypeAdapter(dict[str, str])


def _read_names[T](path: Path, parse: Callable[[bytes], T]) -> T | None:
    if not path.exists():
        return None
    try:
        return parse(path.read_bytes())
    except ValueError as e:  # JSON·형식 오류(pydantic ValidationError 포함)
        raise ValueError(f"이름 파일이 틀렸다: {path} ({e})") from e


def _names(tone_dir: Path) -> tuple[str | None, dict[str, str]]:
    """(톤 제목, 모델 ID → 이름). 파일이 없으면 비어 있고, 틀린 파일은 에러다."""
    title = _read_names(tone_dir / "tone.json", lambda b: _ToneFile.model_validate_json(b).title)
    return title, _read_names(tone_dir / "models.json", _MODEL_NAMES.validate_json) or {}


def display_names(
    store: Store,
    profiles: Sequence[pipeline.Profile],
    tags: Mapping[str, CaptureTags] | None = None,
) -> dict[str, str]:
    """캡처마다 사람에게 보일 이름 — 화면과 CLI가 같은 이름을 쓴다.

    태그의 이름(에이전트가 톤·모델 이름을 확인해 단 것)이 먼저다. 태그가 없으면 '톤 제목 / 캡처
    이름'이고, 캡처 이름은 models.json → `.nam` metadata의 name → 파일 이름 순으로 찾는다. 톤
    제목이 없으면 캡처 이름만. `.nam`의 gear_make·gear_model은 캡처와 맞지 않는 일이 많아 쓰지
    않는다. `tags`를 주지 않으면 태그 파일을 읽는다.
    """
    tags = load_tags(store) if tags is None else tags
    named = {d: _names(d) for d in {p.path.parent for p in profiles}}

    def clean(s: object) -> str:
        return " ".join(str(s).split())

    out = {}
    for p in profiles:
        if p.profile_id in tags:
            out[p.profile_id] = tags[p.profile_id].label
            continue
        title, names = named[p.path.parent]
        model = clean(names.get(p.path.stem) or p.metadata.get("name") or "") or p.path.stem
        out[p.profile_id] = f"{clean(title)} / {model}" if title and clean(title) else model
    return out


def captures(
    store: Store, defects: Mapping[str, Sequence[str]], untagged: bool = False
) -> list[dict]:
    """의미 등급의 판정 재료: 태그를 달 수 있는 캡처(Gate 0 통과)마다 이름·장비·소리·현재 태그.

    `untagged`면 태그 파일에 아직 없는 캡처만 준다. 파일 경로순.
    """
    tags = load_tags(store)
    root = pipeline.library_dir(store)
    profiles = [p for p in pipeline.list_profiles(store) if p.profile_id in defects]
    if untagged:
        profiles = [p for p in profiles if p.profile_id not in tags]
    named = {d: _names(d) for d in {p.path.parent for p in profiles}}
    out = []
    for p in sorted(profiles, key=lambda p: p.path):
        title, names = named[p.path.parent]
        sound = descriptors(pipeline.rank_measurement(store, p.profile_id)["features"]["high_dim"])
        t = tags.get(p.profile_id)
        out.append(
            {
                "profile_id": p.profile_id,
                "file": p.path.relative_to(root).as_posix(),
                "tone": title,
                "model": names.get(p.path.stem),
                "gear": {k: p.metadata.get(k) for k in pipeline.GEAR_KEYS},
                "sound": {k: round(v, 2) for k, v in sound.items()},
                "defects": list(defects[p.profile_id]),
                "label": t.label if t else None,
                "tags": [tag.model_dump() for tag in t.tags] if t else [],
            }
        )
    return out
