import hashlib
from collections import Counter
from itertools import count

import pytest

from nam_map.split import MIN_PER_SIDE, split_of, split_profiles


def _side(key: str) -> int:
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) % 2


def _keys_on(side: int, n: int) -> list[str]:
    """해시가 `side`로 가는 합성 그룹 키 n개."""
    out = []
    for i in count():
        if _side(k := f"tone-{i}") == side:
            out.append(k)
            if len(out) == n:
                return out


def test_split_of_matches_hash_rule():
    keys = [f"tone-{i}" for i in range(50)] + ["", "40404", "Acme+Test 100"]
    assert [split_of(k) for k in keys] == [_side(k) for k in keys]


def test_both_sides_reachable_in_fixture():
    assert {split_of(k) for k in _keys_on(0, 3) + _keys_on(1, 3)} == {0, 1}


def _items(cal_sizes: list[int], score_sizes: list[int]):
    """(profile_id, group_key) 목록. 각 그룹 크기를 지정한다."""
    items = []
    for side, sizes in ((0, cal_sizes), (1, score_sizes)):
        for key, size in zip(_keys_on(side, len(sizes)), sizes, strict=True):
            items += [(f"{key}/p{j}", key) for j in range(size)]
    return items


def test_split_profiles_groups_and_summary():
    cal_sizes, score_sizes = [12, 5, 3], [7, 7, 6, 1]
    items = _items(cal_sizes, score_sizes)
    split = split_profiles(items)
    assert split.calibration.profile_ids == [p for p, k in items if _side(k) == 0]
    assert split.scoring.profile_ids == [p for p, k in items if _side(k) == 1]
    assert split.calibration.tones == len(cal_sizes)
    assert split.scoring.tones == len(score_sizes)
    assert split.calibration.largest_tone_share == max(cal_sizes) / sum(cal_sizes)
    assert split.scoring.largest_tone_share == max(score_sizes) / sum(score_sizes)


def test_same_group_always_same_side():
    split = split_profiles(_items([10, 10], [10, 10]))
    sides = {}
    for side, ids in ((0, split.calibration.profile_ids), (1, split.scoring.profile_ids)):
        for pid in ids:
            sides.setdefault(pid.split("/")[0], set()).add(side)
    assert Counter(len(s) for s in sides.values()) == Counter({1: 4})


def test_boundary_exactly_min_per_side_passes():
    split = split_profiles(_items([MIN_PER_SIDE], [MIN_PER_SIDE]))
    assert (len(split.calibration.profile_ids), len(split.scoring.profile_ids)) == (
        MIN_PER_SIDE,
        MIN_PER_SIDE,
    )


@pytest.mark.parametrize(
    ("cal", "score"), [([MIN_PER_SIDE - 1], [MIN_PER_SIDE]), ([MIN_PER_SIDE], [MIN_PER_SIDE - 1])]
)
def test_side_below_min_raises(cal, score):
    with pytest.raises(ValueError, match=f"{MIN_PER_SIDE - 1}개"):
        split_profiles(_items(cal, score))


def test_empty_input_raises():
    with pytest.raises(ValueError, match="0개"):
        split_profiles([])


def test_duplicate_profile_or_empty_key_raises():
    items = _items([MIN_PER_SIDE], [MIN_PER_SIDE])
    with pytest.raises(ValueError, match="중복"):
        split_profiles(items + items[:1])
    with pytest.raises(ValueError, match="그룹 키"):
        split_profiles(items + [("x", "")])
