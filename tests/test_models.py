import hashlib

import pytest
from pydantic import ValidationError

from nam_map.models import (
    Admission,
    AdmissionStatus,
    Archetype,
    Golden,
    VerificationStatus,
)

SHA = hashlib.sha256(b"x").hexdigest()


def test_admission_constructors_set_status_reason_label():
    assert Admission.included("amp").model_dump() == {
        "status": AdmissionStatus.INCLUDED,
        "reason": None,
        "label": "amp",
    }
    assert Admission.excluded("A2 아님: WaveNet").model_dump() == {
        "status": AdmissionStatus.EXCLUDED,
        "reason": "A2 아님: WaveNet",
        "label": None,
    }
    assert Admission.failed("빈 파일").status == "failed"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": "included"},  # 라벨 없음
        {"status": "included", "label": "amp", "reason": "x"},
        {"status": "excluded"},  # 사유 없음
        {"status": "failed", "reason": ""},
        {"status": "excluded", "reason": "x", "label": "amp"},
        {"status": "included", "label": "pedal"},
        {"status": "unknown", "reason": "x"},
    ],
)
def test_admission_rejects_inconsistent_fields(kwargs):
    with pytest.raises(ValidationError):
        Admission(**kwargs)


def test_admission_round_trips_json():
    a = Admission.excluded("gear_type=pedal")
    assert Admission.model_validate_json(a.model_dump_json()) == a


@pytest.mark.parametrize("bad", ["", "abc", SHA.upper(), SHA[:-1] + "g", SHA + "0"])
def test_golden_rejects_malformed_hashes(bad):
    with pytest.raises(ValidationError):
        Golden(profile_id=bad, max_value=1.0, reference_ir_sha256=SHA)
    with pytest.raises(ValidationError):
        Golden(profile_id=SHA, max_value=1.0, reference_ir_sha256=bad)


@pytest.mark.parametrize("mv", [0.0, 1.01])
def test_golden_rejects_out_of_range_max_value(mv):
    with pytest.raises(ValidationError):
        Golden(profile_id=SHA, max_value=mv, reference_ir_sha256=SHA)


def test_archetype_holds_goldens():
    g = Golden(profile_id=SHA, max_value=1.0, reference_ir_sha256=SHA)
    a = Archetype(name="clean", description="깨끗한 미국식 클린", goldens=[g])
    assert a.goldens == [g]
    assert Archetype(name="x", description="y").goldens == []
    with pytest.raises(ValidationError):
        Archetype(name="", description="y")


def test_verification_status_strings():
    assert [s.value for s in VerificationStatus] == ["통과", "미통과", "미검증(사용자 필요)"]
