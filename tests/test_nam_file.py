import hashlib
import json

import pytest
from fixtures import a2_dict, wavenet_submodel, write_nam

from nam_map.models import Admission, AdmissionStatus
from nam_map.nam_file import read_nam

AMP_META = {"gear_type": "amp", "gear_make": "Acme", "gear_model": "Test 100"}


def _a2(**meta):
    return a2_dict(metadata={**AMP_META, **meta})


def _without(d, *path):
    """중첩 dict에서 마지막 키를 뺀 복사본."""
    d = json.loads(json.dumps(d))
    node = d
    for k in path[:-1]:
        node = node[k]
    del node[path[-1]]
    return d


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (_a2(), Admission.included("amp")),
        (_a2(gear_type="amp_cab"), Admission.included("amp_cab")),
        (wavenet_submodel(), Admission.excluded("A2 아님: WaveNet")),
        (a2_dict(metadata=AMP_META, sample_rate=44100), Admission.excluded("sample_rate=44100")),
        (_a2(gear_type="pedal"), Admission.excluded("gear_type=pedal")),
        (_a2(gear_type="studio"), Admission.excluded("gear_type=studio")),
        (
            _without(_a2(), "metadata", "gear_type"),
            Admission.excluded("gear_type 없음 — 라벨 지정 필요"),
        ),
        (_without(_a2(), "metadata"), Admission.excluded("gear_type 없음 — 라벨 지정 필요")),
        ("", Admission.failed("빈 파일")),
        ("[]", Admission.failed("최상위가 JSON 객체가 아님")),
        ("null", Admission.failed("최상위가 JSON 객체가 아님")),
        (_without(_a2(), "architecture"), Admission.failed("키 누락: architecture")),
        (_without(_a2(), "sample_rate"), Admission.failed("키 누락: sample_rate")),
        ({**_a2(), "sample_rate": "48000"}, Admission.failed("sample_rate 형식 오류: '48000'")),
        (_without(_a2(), "config", "submodels"), Admission.failed("키 누락: config.submodels")),
        ({**_a2(), "config": {"submodels": []}}, Admission.failed("submodels 비어 있음")),
        ({**_a2(), "config": {"submodels": 3}}, Admission.failed("submodels 형식 오류: 목록 아님")),
        ({**_a2(), "metadata": []}, Admission.failed("metadata 형식 오류")),
    ],
    ids=[
        "a2_amp",
        "amp_cab",
        "a1",
        "44k",
        "pedal",
        "studio",
        "no_gear_type",
        "no_metadata",
        "empty_file",
        "json_list",
        "json_null",
        "no_architecture",
        "no_sample_rate",
        "sample_rate_str",
        "no_submodels",
        "empty_submodels",
        "submodels_number",
        "metadata_list",
    ],
)
def test_admission_rules(tmp_path, data, expected):
    path = write_nam(tmp_path, data)
    assert read_nam(path, root=tmp_path).admission == expected


def test_broken_json_is_failed_with_parse_reason(tmp_path):
    nf = read_nam(write_nam(tmp_path, '{"architecture": '), root=tmp_path)
    assert nf.admission.status == "failed"
    assert nf.admission.reason.startswith("JSON 파싱 실패: ")


@pytest.mark.parametrize(
    "content",
    [
        "[" * 100_000 + "]" * 100_000,  # 깊은 중첩: RecursionError
        '{"architecture": ' + "9" * 5000 + "}",  # 거대 정수: 자릿수 한도 ValueError
    ],
)
def test_pathological_json_is_failed_not_raised(tmp_path, content):
    # 배치 하나를 통째로 멈추지 않고, 그 파일만 실패(사유)로 남는다(이슈 #6)
    nf = read_nam(write_nam(tmp_path, content), root=tmp_path)
    assert (nf.admission.status, nf.admission.reason[:10]) == ("failed", "JSON 파싱 실패")


@pytest.mark.parametrize(
    ("bad_sub", "index"),
    [({"model": {}}, 1), ({"max_value": 1.0}, 1), ({"max_value": 0.0, "model": {}}, 1), ([], 1)],
)
def test_malformed_submodel_is_failed(tmp_path, bad_sub, index):
    d = _a2()
    d["config"]["submodels"][index] = bad_sub
    nf = read_nam(write_nam(tmp_path, d), root=tmp_path)
    assert nf.admission == Admission.failed(f"submodels[{index}] 형식 오류: max_value·model 필요")


def test_profile_id_is_sha256_of_bytes_and_submodels_exposed(tmp_path):
    d = _a2()
    path = write_nam(tmp_path, d)
    nf = read_nam(path, root=tmp_path)
    assert nf.profile_id == hashlib.sha256(path.read_bytes()).hexdigest()
    assert nf.path == path
    assert nf.metadata == d["metadata"]
    assert nf.submodels == [(s["max_value"], s["model"]) for s in d["config"]["submodels"]]


def test_failed_file_still_has_profile_id(tmp_path):
    path = write_nam(tmp_path, "")
    assert read_nam(path, root=tmp_path).profile_id == hashlib.sha256(b"").hexdigest()


def test_group_key_is_tone_dir_under_root(tmp_path):
    nf = read_nam(write_nam(tmp_path, _a2(), tone_id="40404"), root=tmp_path)
    assert (nf.group_key, nf.group_key_is_fallback) == ("40404", False)


def test_group_key_falls_back_to_gear_make_model_at_root_level(tmp_path):
    nf = read_nam(write_nam(tmp_path, _a2(), tone_id=None), root=tmp_path)
    expected = f"{AMP_META['gear_make']}+{AMP_META['gear_model']}"
    assert (nf.group_key, nf.group_key_is_fallback) == (expected, True)
    assert nf.admission == Admission.included("amp")


def test_root_level_without_gear_make_model_is_excluded(tmp_path):
    d = _without(_a2(), "metadata", "gear_model")
    nf = read_nam(write_nam(tmp_path, d, tone_id=None), root=tmp_path)
    assert nf.group_key is None
    assert nf.admission == Admission.excluded("그룹 키 없음: tone_id·gear_make·gear_model 없음")


@pytest.mark.parametrize(
    ("gear_type", "label", "expected"),
    [
        (None, "amp", Admission.included("amp")),
        (None, "amp_cab", Admission.included("amp_cab")),
        ("amp", "pedal", Admission.excluded("사용자 라벨=pedal")),
        ("amp", "amp_cab", Admission.included("amp_cab")),
        ("studio", "amp", Admission.included("amp")),
    ],
)
def test_user_label_overrides_gear_type(tmp_path, gear_type, label, expected):
    d = _a2() if gear_type is None else _a2(gear_type=gear_type)
    if gear_type is None:
        d = _without(d, "metadata", "gear_type")
    path = write_nam(tmp_path, d)
    labels = {hashlib.sha256(path.read_bytes()).hexdigest(): label}
    assert read_nam(path, root=tmp_path, labels=labels).admission == expected


def test_label_for_other_hash_is_ignored(tmp_path):
    path = write_nam(tmp_path, _a2(gear_type="pedal"))
    labels = {hashlib.sha256(b"other").hexdigest(): "amp"}
    assert read_nam(path, root=tmp_path, labels=labels).admission == Admission.excluded(
        "gear_type=pedal"
    )


@pytest.mark.parametrize(
    "labels",
    [{hashlib.sha256(b"x").hexdigest(): "studio"}, {"not-a-hash": "amp"}],
)
def test_invalid_labels_raise(tmp_path, labels):
    path = write_nam(tmp_path, _a2())
    with pytest.raises(ValueError, match="labels"):
        read_nam(path, root=tmp_path, labels=labels)


def test_directory_named_like_nam_is_failed_not_exception(tmp_path):
    d = tmp_path / "tone" / "dir.nam"
    d.mkdir(parents=True)
    nf = read_nam(d, tmp_path)
    assert nf.admission.status is AdmissionStatus.FAILED
    assert nf.admission.reason.startswith("읽기 실패: IsADirectoryError")
    assert nf.profile_id == hashlib.sha256(str(d).encode()).hexdigest()  # 내용을 못 읽어 경로 해시
