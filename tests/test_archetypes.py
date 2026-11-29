"""아키타입 6개 시드, 추가·수정, 골든 지정(계획 3.1, #14)."""

import hashlib

import numpy as np
import pytest
import soundfile as sf
from pipeline_fixtures import build_library, by_name, set_qtech_raw, write_gate0_thresholds

from nam_map import archetypes, qtech, render
from nam_map.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(root=tmp_path)


def _with_ir(store, tmp_path):
    p = tmp_path / "ir.wav"
    sf.write(p, np.r_[1.0, np.zeros(99)].astype(np.float32), 48000)
    render.set_reference_ir(store, p)
    return hashlib.sha256(p.read_bytes()).hexdigest()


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


@pytest.fixture
def lib(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    first_amp = next(e for e in entries if e.spec.gear_type == "amp")  # 기본 측정값 → pass
    return store, first_amp, by_name(entries)


def test_set_golden_records_reference_ir_sha(lib, tmp_path):
    store, e, _ = lib
    sha = _with_ir(store, tmp_path)
    archetypes.set_golden(store, "Blues_EoB_Vocal", e.profile_id)
    (a,) = [a for a in archetypes.load(store) if a.name == "Blues_EoB_Vocal"]
    assert [(g.profile_id, g.max_value, g.reference_ir_sha256) for g in a.goldens] == [
        (e.profile_id, 1.0, sha)
    ]
    with pytest.raises(ValueError, match="이미"):
        archetypes.set_golden(store, "Blues_EoB_Vocal", e.profile_id)
    archetypes.remove_golden(store, "Blues_EoB_Vocal", e.profile_id)
    assert archetypes.get(store, "Blues_EoB_Vocal").goldens == []


def test_set_golden_requires_reference_ir_and_library_profile(lib, tmp_path):
    store, e, names = lib
    with pytest.raises(ValueError, match="기준 IR"):
        archetypes.set_golden(store, "Blues_EoB_Vocal", e.profile_id)
    _with_ir(store, tmp_path)
    for bad in ("b" * 64, names["cal-near"].profile_id, names["cab-hit"].profile_id):
        with pytest.raises(ValueError, match="Gate 0 pass"):  # 미측정·needs_review·amp_cab
            archetypes.set_golden(store, "Blues_EoB_Vocal", bad)
    with pytest.raises(ValueError, match="없는"):
        archetypes.set_golden(store, "Nope", e.profile_id)
    assert archetypes.get(store, "Blues_EoB_Vocal").goldens == []


def test_set_golden_rejects_a_defect_capture_and_names_the_metrics(lib, tmp_path):
    store, e, _ = lib
    _with_ir(store, tmp_path)
    line = qtech.FAIL_LINE
    set_qtech_raw(
        store, e.profile_id, asr_db=line["asr_db"], tail_dropout_ratio=line["tail_dropout_ratio"]
    )
    with pytest.raises(ValueError, match="결함: asr_db, tail_dropout_ratio"):
        archetypes.set_golden(store, "Blues_EoB_Vocal", e.profile_id)
    assert archetypes.get(store, "Blues_EoB_Vocal").goldens == []
    set_qtech_raw(store, e.profile_id, **{k: v - 1.0 for k, v in line.items()})  # 선 아래로
    archetypes.set_golden(store, "Blues_EoB_Vocal", e.profile_id)
    assert [g.profile_id for g in archetypes.get(store, "Blues_EoB_Vocal").goldens] == [
        e.profile_id
    ]


def test_get_unknown_is_error(store):
    with pytest.raises(ValueError, match="없는 아키타입"):
        archetypes.get(store, "Nope")
