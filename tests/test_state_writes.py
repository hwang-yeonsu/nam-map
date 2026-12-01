"""상태 파일: 쓰다 실패해도 이전 내용이 남고(이슈 #3), 틀린 수정은 쓰기 전에 거부된다(이슈 #6)."""

import stat
from pathlib import Path

import pytest
from pydantic import ValidationError

from nam_map import archetypes, gate0, t3k
from nam_map.store import Store


@pytest.fixture
def failing_replace(monkeypatch):
    """임시 파일에서 최종 경로로 바꾸는 단계에서 디스크가 가득 찬 것처럼 실패한다."""

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr("nam_map.store.os.replace", boom)


def _token(n: int) -> t3k.Token:
    fields = {"access_token": f"access-{n}", "refresh_token": f"refresh-{n}"}
    return t3k.Token(**fields, expires_in=3600, token_type="Bearer")


def test_a_failed_token_save_keeps_the_previous_token(tmp_path: Path, failing_replace) -> None:
    path = tmp_path / "secrets" / "t3k_token.json"
    path.parent.mkdir()
    path.write_text(_token(1).model_dump_json())
    with pytest.raises(OSError, match="disk full"):
        t3k.save_token(_token(2), path)
    assert t3k.load_token(path) == _token(1)  # 회전되기 전 refresh_token이 남는다
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name]  # 임시 파일도 남지 않는다


def test_a_failed_approval_keeps_the_previous_record(tmp_path: Path, failing_replace) -> None:
    cand = tmp_path / "candidates.json"
    cand.write_text(t3k.make_candidates("clean", [5], "search").model_dump_json())
    approvals = tmp_path / "approvals.json"
    before = '{"approvals": []}'
    approvals.write_text(before)
    with pytest.raises(OSError, match="disk full"):
        t3k.approve(cand, approvals)
    assert approvals.read_text() == before


def test_a_failed_scoring_record_leaves_no_half_written_file(tmp_path: Path, failing_replace):
    path = tmp_path / "consumed.json"
    with pytest.raises(OSError, match="disk full"):
        gate0.score_once(path, "set", "th", lambda: {"rate": 1.0}, ["a" * 64])
    assert sorted(p.name for p in tmp_path.iterdir()) == []


def test_editing_an_archetype_without_a_description_writes_nothing(tmp_path: Path) -> None:
    store = Store(root=tmp_path)
    archetypes.add(store, "Surf", "Dick Dale")
    before = store.read_state("archetypes")
    with pytest.raises(ValidationError, match="description"):
        archetypes.edit(store, "Surf", None)
    assert store.read_state("archetypes") == before
    assert archetypes.get(store, "Surf").description == "Dick Dale"  # 다른 명령이 계속 읽힌다


def test_saving_over_a_looser_token_file_leaves_it_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "secrets" / "t3k_token.json"
    path.parent.mkdir()
    path.write_text(_token(1).model_dump_json())
    path.chmod(0o644)
    t3k.save_token(_token(2), path)
    assert (stat.S_IMODE(path.stat().st_mode), t3k.load_token(path)) == (0o600, _token(2))
