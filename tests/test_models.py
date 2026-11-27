import hashlib
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from nam_map.models import (
    Admission,
    AdmissionStatus,
    Approval,
    Archetype,
    EqBand,
    FeatureVector,
    Gate0Result,
    Gate0Verdict,
    Golden,
    QtechResult,
    Recommendation,
    VerificationResult,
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


def test_gate0_result_values():
    r = Gate0Result(verdict="needs_review", slope_db_per_oct=-17.5, cep_peak_db=6.0)
    assert r.verdict is Gate0Verdict.NEEDS_REVIEW
    assert [v.value for v in Gate0Verdict] == ["pass", "cab", "needs_review"]
    with pytest.raises(ValidationError):
        Gate0Result(verdict="maybe", slope_db_per_oct=0.0, cep_peak_db=0.0)


@pytest.mark.parametrize("q", [-0.1, 100.1])
def test_qtech_range(q):
    with pytest.raises(ValidationError):
        QtechResult(max_value=1.0, asr_db=-60.0, r_ring=0.5, d_dyn=0.5, q_tech=q)


@pytest.mark.parametrize("q", [0.0, 100.0])
def test_qtech_range_boundaries_accepted(q):
    assert QtechResult(max_value=1.0, asr_db=-60.0, r_ring=0.5, d_dyn=0.5, q_tech=q).q_tech == q


def test_feature_vector_dimensions():
    fv = FeatureVector(profile_id=SHA, max_value=1.0, high_dim=[0.0] * 96, baseline=[0.0] * 72)
    assert (len(fv.high_dim), len(fv.baseline)) == (96, 72)
    with pytest.raises(ValidationError):
        FeatureVector(profile_id=SHA, max_value=1.0, high_dim=[0.0] * 95, baseline=[0.0] * 72)
    with pytest.raises(ValidationError):
        FeatureVector(profile_id=SHA, max_value=1.0, high_dim=[0.0] * 96, baseline=[0.0] * 73)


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


def test_recommendation_and_eq_band_bounds():
    band = EqBand(freq_hz=1000.0, q=1.0, gain_db=4.5)
    rec = Recommendation(
        archetype="clean",
        method="high_dim",
        rank=1,
        profile_id=SHA,
        distance=1.5,
        distance_breakdown={"d_nl": 1.0},
        q_tech=80.0,
        q_tech_percentile=90.0,
        delta_eq=[band],
    )
    assert rec.delta_eq == [band]
    with pytest.raises(ValidationError):
        EqBand(freq_hz=1000.0, q=1.0, gain_db=4.6)
    with pytest.raises(ValidationError):
        EqBand(freq_hz=99.0, q=1.0, gain_db=0.0)
    with pytest.raises(ValidationError):
        Recommendation.model_validate({**rec.model_dump(), "method": "other"})


def test_verification_status_strings():
    assert [s.value for s in VerificationStatus] == ["통과", "미통과", "미검증(사용자 필요)"]
    v = VerificationResult(name="결함 회귀", status="통과", detail="집계")
    assert v.status is VerificationStatus.PASSED


def test_approval_requires_hash_and_nonempty_ids():
    ts = datetime(2026, 11, 28, tzinfo=UTC)
    a = Approval(candidates_sha256=SHA, tone_ids=["1", "2"], approved_at=ts)
    assert a.tone_ids == ["1", "2"]
    with pytest.raises(ValidationError):
        Approval(candidates_sha256=SHA, tone_ids=[], approved_at=ts)
    with pytest.raises(ValidationError):
        Approval(candidates_sha256="nope", tone_ids=["1"], approved_at=ts)
