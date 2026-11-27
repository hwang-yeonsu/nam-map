"""아키타입 6개 시드, 추가·수정, 골든 지정(계획 3.1, #14)."""

import hashlib

import numpy as np
import pytest
import soundfile as sf

from nam_map import archetypes, render
from nam_map.store import Store

PID = "a" * 64


@pytest.fixture
def store(tmp_path):
    return Store(root=tmp_path)


def _with_ir(store, tmp_path):
    p = tmp_path / "ir.wav"
    sf.write(p, np.r_[1.0, np.zeros(99)].astype(np.float32), 48000)
    render.set_reference_ir(store, p)
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _mark_measured(store, pid=PID):
    store.save_result(pid, {"submodels": {}}, {})


def test_seed_has_design_doc_six_archetypes_without_goldens(store):
    got = archetypes.load(store)
    assert [a.name for a in got] == list(archetypes.SEED_NAMES)
    assert len(got) == 6
    assert [a.goldens for a in got] == [[]] * 6
    assert store.read_state("archetypes") is None  # 읽기만으로는 쓰지 않는다


def test_add_and_edit_persist(store):
    archetypes.add(store, "Surf_Reverb", "Dick Dale / Fender Showman")
    archetypes.edit(store, "Clean_Glassy_Funk", "수정된 설명")
    got = {a.name: a for a in archetypes.load(store)}
    assert list(got) == [*archetypes.SEED_NAMES, "Surf_Reverb"]
    assert got["Surf_Reverb"].description == "Dick Dale / Fender Showman"
    assert got["Clean_Glassy_Funk"].description == "수정된 설명"


def test_add_duplicate_and_edit_missing_are_errors(store):
    with pytest.raises(ValueError, match="이미"):
        archetypes.add(store, "Clean_Glassy_Funk", "x")
    with pytest.raises(ValueError, match="없는"):
        archetypes.edit(store, "Nope", "x")
    with pytest.raises(ValueError):
        archetypes.add(store, "", "x")


def test_set_golden_records_reference_ir_sha(store, tmp_path):
    sha = _with_ir(store, tmp_path)
    _mark_measured(store)
    archetypes.set_golden(store, "Blues_EoB_Vocal", PID)
    (a,) = [a for a in archetypes.load(store) if a.name == "Blues_EoB_Vocal"]
    assert [(g.profile_id, g.max_value, g.reference_ir_sha256) for g in a.goldens] == [
        (PID, 1.0, sha)
    ]
    with pytest.raises(ValueError, match="이미"):
        archetypes.set_golden(store, "Blues_EoB_Vocal", PID)
    archetypes.remove_golden(store, "Blues_EoB_Vocal", PID)
    assert archetypes.get(store, "Blues_EoB_Vocal").goldens == []


def test_set_golden_requires_reference_ir_and_measured_profile(store, tmp_path):
    _mark_measured(store)
    with pytest.raises(ValueError, match="기준 IR"):
        archetypes.set_golden(store, "Blues_EoB_Vocal", PID)
    _with_ir(store, tmp_path)
    with pytest.raises(ValueError, match="측정"):
        archetypes.set_golden(store, "Blues_EoB_Vocal", "b" * 64)
    with pytest.raises(ValueError, match="없는"):
        archetypes.set_golden(store, "Nope", PID)


def test_get_unknown_is_error(store):
    with pytest.raises(ValueError, match="없는 아키타입"):
        archetypes.get(store, "Nope")
