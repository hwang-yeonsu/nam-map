"""아키타입(설계서 §4.3 6개 시드) 추가·수정과 골든 지정. state `archetypes.json`에 저장한다.

골든은 사용자가 기준 IR로 듣고 정한다. 지정 시점의 기준 IR sha256을 함께 기록한다.
"""

from collections.abc import Callable
from functools import wraps
from typing import Literal

from pydantic import TypeAdapter

from nam_map import pipeline, render
from nam_map.models import Archetype, Golden, Term
from nam_map.store import STATE_LOCK, Store


def _locked[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """읽고-고쳐-쓰는 갱신을 스레드끼리 직렬화한다."""

    @wraps(fn)
    def inner(*args: P.args, **kwargs: P.kwargs) -> R:
        with STATE_LOCK:
            return fn(*args, **kwargs)

    return inner


_SEEDS = (
    (
        "Clean_Glassy_Funk",
        "Cory Wong / Nile Rodgers / Mayer Clean",
        "Fender Twin / Blackface Deluxe",
    ),
    (
        "Blues_EoB_Vocal",
        "John Mayer (Continuum/Trio) / Robben Ford",
        "Dumble ODS / Two-Rock Custom",
    ),
    (
        "Vintage_Plexi_Roar",
        "Jimi Hendrix / Eddie Van Halen (Early)",
        "Marshall Super Lead 1959 (Variac)",
    ),
    ("80s_HardRock_Crunch", "Slash / Classic Heavy Metal", "Marshall JCM800 2203 (Boosted)"),
    (
        "90s_Prog_Thrash_Tight",
        "Metallica (MOP/AJFA) / John Petrucci",
        "Mesa/Boogie Mark IIC+ (Lead GEQ)",
    ),
    (
        "Modern_Djent_Surgical",
        "Periphery (Misha Mansoor) / Modern Metalcore",
        "EVH 5150 III Stealth / Revv Gen",
    ),
)
SEED_NAMES = tuple(name for name, _, _ in _SEEDS)
# 설계서 §4.3 서명(아키타입 특징) 중 지금 잴 수 있는 것에서 시작했다.
# (이름, Metric, 맞는 쪽).
# Plexi drive_slope·Djent palm_low는 기준 캡처(핵심, 없으면 계열)가 글과 반대쪽에 있어
# (태그 없음·약함 둘 다와 비교, 톤 단위 95% 구간) 2026-12-02 사용자 결정으로 뒤집었다.
# Clean air도 그때 뒤집었지만 2026-12-09 새 기준 앰프 톤 검정에서 반대로 나와 설계서 방향
# (높음)으로 되돌렸다. 같은 검정에서 확정되고 입력 세기에 덜 흔들리는 항목
# (Clean palm_upmid, Djent palm_high·touch_chord)을 더했다.
_SEED_SIGNATURES: dict[str, tuple[tuple[str, str, Literal["high", "low"]], ...]] = {
    "Clean_Glassy_Funk": (
        ("세게 쳐도 왜곡 적음", "thd_max", "low"),
        ("300~600 Hz 딥", "lowmid", "low"),
        ("6~11 kHz 반짝임", "air", "high"),
        ("팜뮤트 고중음이 빨리 끊김", "palm_upmid", "low"),
    ),
    "Blues_EoB_Vocal": (
        ("짝수차 배음 우세", "even_odd_avg", "high"),
        ("세게 칠수록 왜곡 증가", "drive_slope", "high"),
        ("700 Hz~1 kHz 미드", "mid750", "high"),
    ),
    "Vintage_Plexi_Roar": (
        ("세게 쳐도 왜곡이 덜 늚", "drive_slope", "low"),
        ("2.5~4 kHz 바이트", "bite", "high"),
    ),
    "80s_HardRock_Crunch": (
        ("어퍼미드 중심", "upmid", "high"),
        ("단단한 저역(팜뮤트가 빨리 죽음)", "palm_low", "low"),
    ),
    "90s_Prog_Thrash_Tight": (
        ("홀수차 배음 우세", "even_odd-10", "low"),
        ("팜뮤트 저음이 빨리 끊김", "palm_low", "low"),
        ("750 Hz 스쿱", "mid750", "low"),
    ),
    "Modern_Djent_Surgical": (
        ("홀수차 배음 우세", "even_odd-10", "low"),
        ("60~150 Hz 타이트", "low", "low"),
        ("긴 팜뮤트 저역", "palm_low", "high"),
        ("1.5~3.4 kHz 어택", "upmid", "high"),
        ("팜뮤트 고음이 길게 남음", "palm_high", "high"),
        ("세게 칠수록 밝아짐", "touch_chord", "high"),
    ),
}
_list = TypeAdapter(list[Archetype])


def seeds() -> list[Archetype]:
    return [
        Archetype(
            name=n,
            description=f"{who} — 기준 앰프: {anchor}",
            signature=[Term(label=lb, descriptor=d, prefer=p) for lb, d, p in _SEED_SIGNATURES[n]],
        )
        for n, who, anchor in _SEEDS
    ]


def load(store: Store) -> list[Archetype]:
    data = store.read_state("archetypes")
    if data is None:
        return seeds()
    if isinstance(data, list):
        data = [_with_seed_signature(item) for item in data]
    return _list.validate_python(data)


def _with_seed_signature(item: object) -> object:
    """2026-12-02 전 state엔 signature 키가 없다: 시드만 시드 아키타입 특징으로 채운다."""
    if not isinstance(item, dict) or "signature" in item:
        return item  # 명시적인 []는 그대로 둔다
    terms = _SEED_SIGNATURES.get(item.get("name", ""), ())  # 사용자 아키타입은 빈 아키타입 특징
    sig = [{"label": lb, "descriptor": d, "prefer": p} for lb, d, p in terms]
    return {**item, "signature": sig}


def _save(store: Store, items: list[Archetype]) -> None:
    store.write_state("archetypes", _list.dump_python(items, mode="json"))


def get(store: Store, name: str) -> Archetype:
    for a in load(store):
        if a.name == name:
            return a
    raise ValueError(f"없는 아키타입: {name!r} (있는 것: {[a.name for a in load(store)]})")


def _replace(store: Store, name: str, new: Archetype) -> None:
    items = load(store)
    idx = [a.name for a in items].index(get(store, name).name)
    items[idx] = new
    _save(store, items)


@_locked
def add(store: Store, name: str, description: str) -> None:
    items = load(store)
    if name in {a.name for a in items}:
        raise ValueError(f"이미 있는 아키타입: {name!r}")
    _save(store, [*items, Archetype(name=name, description=description)])


@_locked
def edit(store: Store, name: str, description: str) -> None:
    # model_copy는 검사하지 않는다 — 설명 없이 쓰면 그 뒤 모든 읽기가 깨졌다(이슈 #6)
    a = get(store, name)
    _replace(store, name, Archetype.model_validate({**a.model_dump(), "description": description}))


@_locked
def set_golden(store: Store, name: str, profile_id: str, max_value: float = 1.0) -> None:
    a = get(store, name)
    _, ir_sha = render.reference_ir(store)
    profiles = pipeline.list_profiles(store)
    j = pipeline.gate0_judgments(store, profiles).get(profile_id)
    if j is None or j.verdict != "pass":
        raise ValueError(
            f"골든은 캐비넷 확인에서 앰프 전용으로 판정된 캡처여야 한다: {profile_id} "
            f"(현재 {'측정 없음·제외' if j is None else j.verdict})"
        )
    bad = pipeline.qtech_defects(store, profiles)[profile_id]
    if bad:
        raise ValueError(
            f"골든은 결함 검사를 통과한 프로파일이어야 한다: {profile_id} (결함: {', '.join(bad)})"
        )
    if profile_id in {g.profile_id for g in a.goldens}:
        raise ValueError(f"이미 {name}의 골든이다: {profile_id}")
    g = Golden(profile_id=profile_id, max_value=max_value, reference_ir_sha256=ir_sha)
    _replace(store, name, a.model_copy(update={"goldens": [*a.goldens, g]}))


@_locked
def set_signature(store: Store, name: str, terms: list[Term]) -> None:
    """Metric 이름 검사는 호출하는 쪽(`ranking.set_signature`)이 한다."""
    a = get(store, name)
    _replace(store, name, Archetype.model_validate({**a.model_dump(), "signature": terms}))


@_locked
def remove_golden(store: Store, name: str, profile_id: str) -> None:
    a = get(store, name)
    kept = [g for g in a.goldens if g.profile_id != profile_id]
    if len(kept) == len(a.goldens):
        raise ValueError(f"{name}의 골든이 아니다: {profile_id}")
    _replace(store, name, a.model_copy(update={"goldens": kept}))
