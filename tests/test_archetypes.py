"""아키타입 6개 시드, 추가·수정, 골든 지정(#14)."""

import hashlib

import numpy as np
import pytest
import soundfile as sf
from pipeline_fixtures import build_library, by_name, set_qtech_raw, write_gate0_thresholds
from pydantic import ValidationError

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


def test_state_from_before_signatures_gets_the_seed_signatures_on_read(store):
    # 2026-12-02 전 state엔 signature 키가 없다: 시드는 시드 서명, 사용자 아키타입은 빈 서명
    old = [{"name": a.name, "description": a.description} for a in archetypes.seeds()]
    old.append({"name": "Surf", "description": "Dick Dale", "goldens": []})
    old[1]["signature"] = []  # 명시적으로 비운 시드는 그대로 둔다
    store.write_state("archetypes", old)
    got = {a.name: a.signature for a in archetypes.load(store)}
    seed = {a.name: a.signature for a in archetypes.seeds()}
    blues = archetypes.SEED_NAMES[1]
    assert got == {**seed, blues: [], "Surf": []}


def test_seed_signatures_are_pinned():
    # 설계서 §4.3 서명(2026-11-29 실측으로 잴 수 있는 것만)에서 시작했다. 바뀌면 서열이 바뀐다.
    # Plexi·Djent 두 항목은 2026-12-02 기준 캡처가 실제로 가는 방향으로 뒤집었다.
    # 2026-12-09 새 기준 앰프 톤 검정: Clean air를 설계서 방향으로 되돌리고 확정 항목 셋을 더했다
    got = {
        a.name: [(t.label, t.descriptor, t.prefer) for t in a.signature] for a in archetypes.seeds()
    }
    assert got == {
        "Clean_Glassy_Funk": [
            ("세게 쳐도 왜곡 적음", "thd_max", "low"),
            ("300~600 Hz 딥", "lowmid", "low"),
            ("6~11 kHz 반짝임", "air", "high"),
            ("팜뮤트 고중음이 빨리 끊김", "palm_upmid", "low"),
        ],
        "Blues_EoB_Vocal": [
            ("짝수차 배음 우세", "even_odd_avg", "high"),
            ("세게 칠수록 왜곡 증가", "drive_slope", "high"),
            ("700 Hz~1 kHz 미드", "mid750", "high"),
        ],
        "Vintage_Plexi_Roar": [
            ("세게 쳐도 왜곡이 덜 늚", "drive_slope", "low"),
            ("2.5~4 kHz 바이트", "bite", "high"),
        ],
        "80s_HardRock_Crunch": [
            ("어퍼미드 중심", "upmid", "high"),
            ("단단한 저역(팜뮤트가 빨리 죽음)", "palm_low", "low"),
        ],
        "90s_Prog_Thrash_Tight": [
            ("홀수차 배음 우세", "even_odd-10", "low"),
            ("팜뮤트 저음이 빨리 끊김", "palm_low", "low"),
            ("750 Hz 스쿱", "mid750", "low"),
        ],
        "Modern_Djent_Surgical": [
            ("홀수차 배음 우세", "even_odd-10", "low"),
            ("60~150 Hz 타이트", "low", "low"),
            ("긴 팜뮤트 저역", "palm_low", "high"),
            ("1.5~3.4 kHz 어택", "upmid", "high"),
            ("팜뮤트 고음이 길게 남음", "palm_high", "high"),
            ("세게 칠수록 밝아짐", "touch_chord", "high"),
        ],
    }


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
    with pytest.raises(ValidationError) as e:
        archetypes.add(store, "", "x")
    assert [(x["loc"], x["type"]) for x in e.value.errors()] == [(("name",), "string_too_short")]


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
        with pytest.raises(
            ValueError, match="캐비넷 확인에서 앰프 전용으로 판정된"
        ):  # 미측정·needs_review·amp_cab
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


def test_seed_descriptions_name_the_reference_amp_in_plain_words():
    # 2026-12-05 사용자 결정: 화면 용어는 일반어로('앵커' → '기준 앰프')
    assert [a.description.split(" — ")[1].split(": ")[0] for a in archetypes.seeds()] == [
        "기준 앰프"
    ] * len(archetypes.SEED_NAMES)
