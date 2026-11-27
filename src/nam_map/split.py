"""앰프 전용 프로파일의 조정용·채점용 결정적 분할(계획 3.3). 단위는 파일이 아니라 그룹(톤)."""

import hashlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

CALIBRATION, SCORING = 0, 1
MIN_PER_SIDE = 20


def split_of(group_key: str) -> int:
    """0 = 조정용, 1 = 채점용. 이 규칙은 상수이며 바꾸지 않는다."""
    return int(hashlib.sha256(group_key.encode()).hexdigest()[:8], 16) % 2


@dataclass(frozen=True)
class Side:
    profile_ids: list[str]
    tones: int
    largest_tone_share: float  # 가장 큰 톤의 프로파일 수 / 이 쪽 프로파일 수


@dataclass(frozen=True)
class Split:
    calibration: Side
    scoring: Side


def split_profiles(items: Sequence[tuple[str, str]]) -> Split:
    """`items` = [(profile_id, group_key)]. 어느 쪽이든 MIN_PER_SIDE 미만이면 ValueError."""
    ids = [pid for pid, _ in items]
    if len(set(ids)) != len(ids):
        raise ValueError("profile_id 중복")
    if any(not key for _, key in items):
        raise ValueError("빈 그룹 키")
    sides = []
    for side, name in ((CALIBRATION, "조정용"), (SCORING, "채점용")):
        members = [(pid, key) for pid, key in items if split_of(key) == side]
        if len(members) < MIN_PER_SIDE:
            raise ValueError(f"{name} 앰프 전용 {len(members)}개 < {MIN_PER_SIDE}")
        per_tone = Counter(key for _, key in members)
        sides.append(
            Side(
                profile_ids=[pid for pid, _ in members],
                tones=len(per_tone),
                largest_tone_share=max(per_tone.values()) / len(members),
            )
        )
    return Split(*sides)
