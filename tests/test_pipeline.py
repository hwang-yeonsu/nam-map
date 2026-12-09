"""판정 조립(pipeline): 모집단 정의, 조정 입력 집합, 읽을 때마다 재계산."""

import hashlib
import json
import os
from dataclasses import replace
from functools import partial

import numpy as np
import pytest
from fixtures import a2_dict, write_nam
from pipeline_fixtures import (
    CAB_SLOPE,
    NEAR_SLOPE,
    build_library,
    by_name,
    gate0_raw,
    qtech_raw,
    set_qtech_raw,
    write_gate0_thresholds,
)

from nam_map import gate0, measure, pipeline, qtech, runner
from nam_map.models import Admission, AdmissionStatus
from nam_map.nam_file import read_nam
from nam_map.store import REFERENCE_IRS, irs_sha256


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    return build_library(tmp_path_factory.mktemp("lib"))


def _ids(entries, pred):
    return {e.profile_id for e in entries if pred(e)}


# ---- 프로파일 목록 ----


def test_list_profiles_admission_and_measured(lib):
    store, entries = lib
    profiles = {p.profile_id: p for p in pipeline.list_profiles(store)}
    assert set(profiles) == {e.profile_id for e in entries}
    for e in entries:
        p = profiles[e.profile_id]
        if e.spec.gear_type == "pedal":
            assert p.admission == Admission.excluded("gear_type=pedal")
            assert p.measured is False
        else:
            assert p.admission == Admission.included(e.spec.gear_type)
            assert p.measured is True
        assert p.group_key == e.spec.tone


def test_list_profiles_requires_evaluate(tmp_path):
    with pytest.raises(ValueError, match="evaluate"):
        pipeline.list_profiles(pipeline.Store(root=tmp_path))


def test_unmeasured_included_profile_is_error_not_dropped(tmp_path):
    store, entries = build_library(tmp_path)
    store.results_dir.joinpath(f"{entries[0].profile_id}.json").unlink()
    profiles = pipeline.list_profiles(store)
    assert [p.measured for p in profiles if p.profile_id == entries[0].profile_id] == [False]
    with pytest.raises(ValueError, match="측정 안 된 포함 프로파일 1개"):
        pipeline.require_measured(profiles)


def test_results_made_with_other_reference_irs_count_as_unmeasured(tmp_path):
    store, entries = build_library(tmp_path)
    # 다른 기준 IR로 evaluate를 다시 시작한 직후: config의 지문이 저장된 결과와 다르다
    store.write_state("config", {**store.read_state("config"), REFERENCE_IRS: "a" * 64})
    profiles = pipeline.list_profiles(store)
    n = sum(e.spec.gear_type in ("amp", "amp_cab") for e in entries)
    assert [p.measured for p in pipeline.included(profiles)] == [False] * n
    with pytest.raises(ValueError, match=f"측정 안 된 포함 프로파일 {n}개"):
        pipeline.require_measured(profiles)


def test_evaluate_with_bad_workers_stops_before_it_records_other_reference_irs(tmp_path):
    # 잘못된 인자로 멈춘 실행이 기준 IR 지문을 바꿔 측정된 결과를 미측정으로 만들지 않는다
    store, entries = build_library(tmp_path)
    config = store.read_state("config")
    ir_dir = tmp_path / "irs"
    _write_wav(ir_dir / pipeline.REFERENCE_TONE / "a.wav", gate0.synth_cab_responses(1)[0])
    with pytest.raises(ValueError, match="workers는 1 이상이어야 한다: 0"):
        pipeline.evaluate(tmp_path / "lib", store, ir_dir, workers=0)
    n = sum(e.spec.gear_type in ("amp", "amp_cab") for e in entries)
    assert store.read_state("config") == config
    assert [p.measured for p in pipeline.included(pipeline.list_profiles(store))] == [True] * n


def test_evaluate_measures_again_when_the_reference_irs_change(tmp_path):
    lib = tmp_path / "lib"
    amp = write_nam(lib, a2_dict(metadata={"gear_type": "amp", "gear_make": "A"}), "t1", "a.nam")
    store = pipeline.Store(root=tmp_path / "local")
    ir_dir = tmp_path / "irs"
    first, second = gate0.synth_cab_responses(2)
    _write_wav(ir_dir / pipeline.REFERENCE_TONE / "a.wav", first)
    pipeline.evaluate(lib, store, ir_dir, workers=1)
    _write_wav(ir_dir / pipeline.REFERENCE_TONE / "a.wav", second)  # 같은 이름, 다른 내용
    pipeline.evaluate(lib, store, ir_dir, workers=1)
    assert pipeline.read_eval_log(store)["measured"] == 1  # 캐시로 건너뛰지 않았다
    want = irs_sha256(pipeline.reference_irs(ir_dir))
    pid = hashlib.sha256(amp.read_bytes()).hexdigest()
    saved = json.loads((store.results_dir / f"{pid}.json").read_text())
    assert (store.read_state("config")[REFERENCE_IRS], saved[REFERENCE_IRS]) == (want, want)
    assert [p.measured for p in pipeline.list_profiles(store)] == [True]


def test_inference_failure_from_evaluate_log_is_failed(tmp_path):
    store, entries = build_library(tmp_path)
    pid = entries[0].profile_id
    store.results_dir.joinpath(f"{pid}.json").unlink()
    (store.root / pipeline.EVAL_LOG).write_text(
        json.dumps({"inference_failures": {pid: "추론 실패: RuntimeError: x"}})
    )
    (p,) = [p for p in pipeline.list_profiles(store) if p.profile_id == pid]
    assert p.admission == Admission.failed("추론 실패: RuntimeError: x")
    pipeline.require_measured(pipeline.list_profiles(store))  # 실패는 미측정 에러가 아니다


def test_a_save_failure_is_logged_and_listed_like_an_inference_failure(tmp_path):
    lib = tmp_path / "lib"
    amp = write_nam(lib, a2_dict(metadata={"gear_type": "amp", "gear_make": "A"}), "t1", "a.nam")
    store = pipeline.Store(root=tmp_path / "local")
    ir_dir = tmp_path / "irs"
    _write_wav(ir_dir / pipeline.REFERENCE_TONE / "a.wav", gate0.synth_cab_responses(2)[0])
    pid = hashlib.sha256(amp.read_bytes()).hexdigest()
    (store.results_dir / f"{pid}.npz").mkdir(parents=True)  # 결과 자리를 막아 저장이 실패한다
    (rec,) = pipeline.evaluate(lib, store, ir_dir, workers=1)
    reason = rec.admission.reason
    assert reason.startswith("저장 실패: IsADirectoryError")
    assert pipeline.read_eval_log(store)["inference_failures"] == {pid: reason}
    (p,) = pipeline.list_profiles(store)
    assert (p.admission, p.measured) == (Admission.failed(reason), False)


def test_user_label_applies_at_read_time(tmp_path):
    store, entries = build_library(tmp_path)
    pedal = by_name(entries)["pedal"]
    store.write_state("labels", {pedal.profile_id: "amp"})
    (p,) = [p for p in pipeline.list_profiles(store) if p.profile_id == pedal.profile_id]
    assert (p.admission, p.measured) == (Admission.included("amp"), False)


def test_esr_flag_reads_training_metadata(tmp_path):
    store, _ = build_library(tmp_path, specs=[], measure=False)
    lib_dir = tmp_path / "lib"
    meta = {"gear_type": "amp", "gear_make": "A", "gear_model": "B"}
    write_nam(
        lib_dir, a2_dict(metadata={**meta, "training": {"validation_esr": 0.01}}), "t", "a.nam"
    )
    write_nam(lib_dir, a2_dict(metadata=meta, seed=3), "t", "b.nam")
    flags = sorted(p.has_esr for p in pipeline.list_profiles(store))
    assert flags == [False, True]


def _count_reads(monkeypatch):
    """pipeline.read_nam이 읽은 파일 이름을 모은다."""
    seen: list[str] = []
    real = pipeline.read_nam

    def counting(path, *a, **kw):
        seen.append(path.name)
        return real(path, *a, **kw)

    monkeypatch.setattr(pipeline, "read_nam", counting)
    return seen


def test_list_profiles_reports_an_unreadable_path_as_failed(tmp_path):
    store, entries = build_library(tmp_path)
    (tmp_path / "lib" / "x" / "dir.nam").mkdir(parents=True)
    by_path = {p.path.name: p for p in pipeline.list_profiles(store)}
    assert by_path["dir.nam"].admission.status is AdmissionStatus.FAILED
    assert by_path["dir.nam"].admission.reason.startswith("읽기 실패: IsADirectoryError")
    assert len(by_path) == len(entries) + 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root는 권한과 무관하게 읽는다")
def test_list_profiles_reads_again_a_file_that_failed_to_read(tmp_path):
    store, entries = build_library(tmp_path)
    amp = next(e for e in entries if e.spec.gear_type == "amp")

    def listed():
        (p,) = [p for p in pipeline.list_profiles(store) if p.path.name == amp.path.name]
        return p

    amp.path.chmod(0)
    try:
        assert listed().admission.reason.startswith("읽기 실패: PermissionError")
    finally:
        amp.path.chmod(0o644)  # 권한만 바뀐다: mtime·크기는 그대로다
    p = listed()
    assert (p.profile_id, p.admission, p.measured) == (
        amp.profile_id,
        Admission.included("amp"),
        True,
    )


def test_qtech_scores_work_without_the_array_files(tmp_path):
    store, _ = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    profiles = pipeline.list_profiles(store)
    want = pipeline.qtech_scores(store, profiles)
    arrays = list(store.results_dir.glob("*.npz"))
    for p in arrays:
        p.unlink()
    assert len(arrays) > 0
    assert pipeline.qtech_scores(store, profiles) == want


def test_list_profiles_does_not_reread_unchanged_files(tmp_path, monkeypatch):
    store, entries = build_library(tmp_path)
    seen = _count_reads(monkeypatch)
    first = pipeline.list_profiles(store)
    assert sorted(seen) == sorted(e.path.name for e in entries)  # 처음엔 전부 읽는다
    seen.clear()
    assert pipeline.list_profiles(store) == first
    assert seen == []  # 두 번째는 stat만


def test_list_profiles_reparses_only_the_changed_file(tmp_path, monkeypatch):
    store, entries = build_library(tmp_path)
    pipeline.list_profiles(store)
    target = entries[0]
    data = json.loads(target.path.read_text())
    data["metadata"]["note"] = "edited"  # 크기가 바뀐다
    target.path.write_text(json.dumps(data))
    seen = _count_reads(monkeypatch)
    ids = {p.profile_id for p in pipeline.list_profiles(store)}
    assert seen == [target.path.name]
    edited = hashlib.sha256(target.path.read_bytes()).hexdigest()
    assert ids == {e.profile_id for e in entries if e is not target} | {edited}


def test_list_profiles_applies_label_changes_without_rereading_other_files(tmp_path, monkeypatch):
    store, entries = build_library(tmp_path)
    pipeline.list_profiles(store)
    pedal = by_name(entries)["pedal"]
    store.write_state("labels", {pedal.profile_id: "amp"})
    seen = _count_reads(monkeypatch)
    profiles = {p.profile_id: p for p in pipeline.list_profiles(store)}
    assert seen == [pedal.path.name]  # 라벨된 파일만 다시 판정
    assert profiles[pedal.profile_id].admission == Admission.included("amp")
    store.write_state("labels", {})  # 라벨을 지우면 gear_type 판정으로 돌아간다
    back = {p.profile_id: p for p in pipeline.list_profiles(store)}
    assert back[pedal.profile_id].admission == Admission.excluded("gear_type=pedal")


def test_list_profiles_rejects_invalid_labels_even_when_cached(tmp_path):
    store, entries = build_library(tmp_path)
    pipeline.list_profiles(store)
    store.write_state("labels", {entries[0].profile_id: "bogus"})
    with pytest.raises(ValueError, match="labels 항목 오류"):
        pipeline.list_profiles(store)


def test_profile_keeps_nam_metadata(tmp_path):
    store, entries = build_library(tmp_path)
    for p in pipeline.list_profiles(store):
        e = next(e for e in entries if e.profile_id == p.profile_id)
        assert p.metadata["gear_make"] == "Acme"
        assert p.metadata["gear_model"] == e.spec.tone
        assert p.metadata["gear_type"] == e.spec.gear_type


# ---- 분할 배선 ----


def test_amp_split_uses_label_amp_profiles_by_group(lib):
    store, entries = lib
    split = pipeline.amp_split(pipeline.list_profiles(store))
    amp = [e for e in entries if e.spec.gear_type == "amp"]
    assert set(split.calibration.profile_ids) == _ids(amp, lambda e: e.side == 0)
    assert set(split.scoring.profile_ids) == _ids(amp, lambda e: e.side == 1)


# ---- 조정 입력 집합 ----


def test_gate0_calibrate_input_is_all_calibration_half_amp(lib, monkeypatch):
    store, entries = lib
    seen = {}
    real = gate0.calibrate

    def spy(neg, pos_real, pos_synth, **kw):
        seen.update(neg=neg, pos_real=pos_real, pos_synth=pos_synth)
        return real(neg, pos_real, pos_synth, **kw)

    monkeypatch.setattr(pipeline.gate0, "calibrate", spy)
    real_irs = gate0.synth_cab_responses(3)[:1]
    synth_irs = gate0.synth_cab_responses(3)[1:]
    pipeline.calibrate_gate0(store, real_irs, synth_irs, real_ir_excluded=2)

    expected = [e for e in entries if e.spec.gear_type == "amp" and e.side == 0]
    # Gate 0 판정으로 거르지 않는다: 신호 cab·경계 프로파일도 들어간다
    assert {"cal-cab-like", "cal-near"} <= {e.spec.name for e in expected}
    want = {gate0.Gate0Measurement(**gate0_raw(e.spec, e.index)) for e in expected}
    assert set(seen["neg"]) == want
    assert len(seen["neg"]) == len(expected)
    assert (len(seen["pos_real"]), len(seen["pos_synth"])) == (len(expected), 2 * len(expected))

    saved = store.read_calibration("gate0")
    assert saved["input_fingerprint"] == gate0.fingerprint(sorted(e.profile_id for e in expected))
    assert saved["n_negative"] == len(expected)
    assert (saved["n_positive_real"], saved["n_positive_synth"]) == (
        len(expected),
        2 * len(expected),
    )
    assert saved["real_ir_included"] == 1
    assert saved["real_ir_excluded"] == 2
    assert saved["calibration_tones"] == len({e.spec.tone for e in expected})
    assert set(saved["thresholds"]) == {"theta_slope", "theta_cep", "delta_slope", "delta_cep"}


def test_gate0_positives_convolve_full_s2_output(tmp_path):
    """합성 양성 = 저장된 S2 원출력 전체 ⊛ IR 을 버스트 분석 구간으로 자른 측정값."""
    from scipy.signal import fftconvolve

    from nam_map import stimuli as st

    store, entries = build_library(tmp_path)
    h = gate0.synth_cab_responses(1)[0]
    _, arrays = store.load_result(entries[0].profile_id)
    a, b = st.build_stimuli()["s2"].segments["burst"]
    y = arrays["s2_out_1.0"].astype(np.float64)
    want = gate0.measure(fftconvolve(y, h)[a + st.RF : b])
    got = pipeline.cab_positive(y, h)
    assert got.slope_db_per_oct == pytest.approx(want.slope_db_per_oct, rel=1e-9)
    assert got.cep_peak_db == pytest.approx(want.cep_peak_db, rel=1e-9)


def test_qtech_calibrate_input_is_calibration_half_gate0_pass(tmp_path, monkeypatch):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    seen = []
    real = qtech.calibrate
    monkeypatch.setattr(pipeline.qtech, "calibrate", lambda rows: seen.extend(rows) or real(rows))
    pipeline.calibrate_qtech(store)

    names = by_name(entries)
    expected = [
        e
        for e in entries
        if e.spec.gear_type == "amp" and e.side == 0 and e.spec.slope not in (CAB_SLOPE, NEAR_SLOPE)
    ]
    # 캐비넷처럼 보이는 조정용 캡처 둘은 기울기로 빠진다
    assert [names[n].spec.slope for n in ("cal-near", "cal-cab-like")] == [NEAR_SLOPE, CAB_SLOPE]
    assert sorted(r["asr_db"] for r in seen) == sorted(
        qtech_raw(e.index)["asr_db"] for e in expected
    )
    meta = store.read_calibration("qtech_meta")
    assert meta["input_fingerprint"] == gate0.fingerprint(sorted(e.profile_id for e in expected))
    assert meta["calibration_profiles"] == len(expected)
    assert meta["calibration_tones"] == len({e.spec.tone for e in expected})
    assert set(store.read_calibration("qtech")) == set(qtech.METRICS)


def test_qtech_calibrate_requires_gate0_calibration(tmp_path):
    store, _ = build_library(tmp_path)
    with pytest.raises(ValueError, match="캐비넷 확인 조정 없음 — `nam-map gate0 calibrate`"):
        pipeline.calibrate_qtech(store)


# ---- 읽을 때마다 재계산 ----


def test_gate0_judgments_recompute_when_calibration_changes(tmp_path):
    store, entries = build_library(tmp_path)
    e = by_name(entries)["cal-near"]  # slope ≈ −17.8
    write_gate0_thresholds(store)
    profiles = pipeline.list_profiles(store)
    assert pipeline.gate0_judgments(store, profiles)[e.profile_id].verdict == "needs_review"
    write_gate0_thresholds(store, theta_slope=-30.0)
    assert pipeline.gate0_judgments(store, profiles)[e.profile_id].verdict == "pass"


def test_user_gate0_decision_resolves_only_needs_review(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    names = by_name(entries)
    near, hit = names["cal-near"].profile_id, names["cab-hit"].profile_id
    ir = "c" * 64
    pipeline.decide_gate0(store, near, "pass", ir)
    pipeline.decide_gate0(store, near, "cab", ir)  # 마지막 결정이 남는다
    with pytest.raises(ValueError, match="캐비넷 확인 필요 항목이 아니다"):
        pipeline.decide_gate0(store, hit, "pass", ir)
    with pytest.raises(ValueError, match=r"결정은 pass\|cab"):
        pipeline.decide_gate0(store, near, "maybe", ir)
    j = pipeline.gate0_judgments(store, pipeline.list_profiles(store))
    assert (j[near].verdict, j[hit].verdict) == ("cab", "cab")
    rec = store.read_state("listening")
    assert [(r["kind"], r["profile_id"], r["decision"], r["ir_sha256"]) for r in rec] == [
        ("gate0_decision", near, "pass", ir),
        ("gate0_decision", near, "cab", ir),
    ]


def test_gate0_judgments_cover_included_labels(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    j = pipeline.gate0_judgments(store, pipeline.list_profiles(store))
    names = by_name(entries)
    assert set(j) == _ids(entries, lambda e: e.spec.gear_type in ("amp", "amp_cab"))
    got = {n: j[names[n].profile_id].verdict for n in ("cab-hit", "cab-miss", "score-cab-like")}
    assert got == {"cab-hit": "cab", "cab-miss": "needs_review", "score-cab-like": "needs_review"}


def test_qtech_scores_recompute_and_only_gate0_pass(tmp_path):
    store, _ = build_library(tmp_path)
    write_gate0_thresholds(store)
    written = pipeline.calibrate_qtech(store)
    profiles = pipeline.list_profiles(store)
    s1 = pipeline.qtech_scores(store, profiles)
    j = pipeline.gate0_judgments(store, profiles)
    assert set(s1) == {pid for pid, d in j.items() if d.verdict == "pass"}
    first = next(iter(s1))
    assert set(s1[first]) == {"0.5", "1.0"}

    cal = qtech.load_calibration(store.calibration_dir / "qtech.json")
    assert cal == written  # 쓴 조정을 그대로 읽는다
    shifted = {k: {"tau": p.tau - 5.0, "s": p.s} for k, p in cal.items()}
    store.write_calibration("qtech", shifted)
    s2 = pipeline.qtech_scores(store, profiles)
    assert s2[first]["1.0"].q < s1[first]["1.0"].q


def _calibration_files(store):
    return {n: store.read_calibration(n) for n in ("qtech", "qtech_meta")}


def test_qtech_scores_recalibrate_after_a_gate0_threshold_change(tmp_path):
    store, _ = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    write_gate0_thresholds(store, theta_slope=-25.0)
    new_fp = pipeline.thresholds_fingerprint(pipeline.gate0_thresholds(store))
    pipeline.qtech_scores(store, pipeline.list_profiles(store))  # 예외 없이 다시 조정한다
    got = _calibration_files(store)
    assert got["qtech_meta"]["gate0_fingerprint"] == new_fp
    pipeline.calibrate_qtech(store)  # 같은 데이터로 손수 다시 조정한 것과 같다
    assert got == _calibration_files(store)


def test_qtech_scores_refuse_a_threshold_change_they_cannot_recalibrate_for(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    write_gate0_thresholds(store, theta_slope=-25.0)
    amp = next(e for e in entries if e.spec.gear_type == "amp")
    (store.results_dir / f"{amp.profile_id}.json").unlink()  # 측정 안 된 캡처: 다시 조정할 수 없다
    with pytest.raises(ValueError, match="캐비넷 확인 임계값이 바뀌었다"):
        pipeline.qtech_scores(store, pipeline.list_profiles(store))


def test_qtech_scores_recalibrate_once_the_calibration_population_moved(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    names, ir = by_name(entries), "c" * 64

    def stale() -> bool:
        return pipeline.qtech_stale(store, pipeline.list_profiles(store))

    assert stale() is False  # 조정 전: 낡을 조정이 없다
    pipeline.calibrate_qtech(store)
    before = store.read_calibration("qtech_meta")["calibration_profiles"]
    assert stale() is False
    pipeline.decide_gate0(store, names["score-cab-like"].profile_id, "pass", ir)  # 채점용 절반
    assert stale() is False
    pipeline.decide_gate0(store, names["cal-near"].profile_id, "pass", ir)  # 조정용 절반에 하나 더
    assert stale() is True
    # 점수를 낼 때 지금 모집단으로 다시 조정한다 — 방금 pass가 된 캡처도 조정에 든다
    scores = pipeline.qtech_scores(store, pipeline.list_profiles(store))
    assert names["cal-near"].profile_id in scores
    assert (stale(), store.read_calibration("qtech_meta")["calibration_profiles"]) == (
        False,
        before + 1,
    )


def test_qtech_scores_keep_the_old_calibration_while_a_capture_is_unmeasured(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    saved = _calibration_files(store)
    cal = [e for e in entries if e.spec.gear_type == "amp" and e.side == 0]
    passing = next(e for e in cal if e.spec.slope not in (CAB_SLOPE, NEAR_SLOPE))
    (store.results_dir / f"{passing.profile_id}.json").unlink()  # 아직 안 잰 캡처
    profiles = pipeline.list_profiles(store)
    scores = pipeline.qtech_scores(store, profiles)  # 다시 조정할 수 없다 — 옛 조정으로 낸다
    assert (passing.profile_id in scores, _calibration_files(store)) == (False, saved)
    assert pipeline.qtech_stale(store, profiles) is True


def test_qtech_staleness_counts_an_unmeasured_capture_out_and_survives_a_too_small_split(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    cal = [e for e in entries if e.spec.gear_type == "amp" and e.side == 0]
    passing = next(e for e in cal if e.spec.slope not in (CAB_SLOPE, NEAR_SLOPE))
    (store.results_dir / f"{passing.profile_id}.json").unlink()  # 아직 안 잰 캡처
    assert pipeline.qtech_stale(store, pipeline.list_profiles(store)) is True
    for e in cal:  # 조정용 앰프 전용이 20개 아래: 지금은 조정 모집단을 만들 수 없다
        e.path.unlink()
    assert pipeline.qtech_stale(store, pipeline.list_profiles(store)) is True


def test_qtech_staleness_is_an_answer_even_without_the_gate0_calibration(tmp_path):
    store, _ = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    (store.calibration_dir / "gate0.json").unlink()  # Gate 0 판정을 낼 수 없다
    assert pipeline.qtech_stale(store, pipeline.list_profiles(store)) is True


def test_qtech_defects_cover_gate0_pass_and_read_the_rank_submodel(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)  # Q_tech 조정 없이도 된다(선은 상수다)
    profiles = pipeline.list_profiles(store)
    j = pipeline.gate0_judgments(store, profiles)
    passed = sorted(pid for pid, d in j.items() if d.verdict == "pass")
    hit, lite_only = passed[0], passed[1]
    review = by_name(entries)["cal-near"].profile_id
    line = qtech.FAIL_LINE
    set_qtech_raw(store, hit, asr_db=line["asr_db"], tail_dropout_ratio=line["tail_dropout_ratio"])
    set_qtech_raw(store, lite_only, mv="0.5", ring_peak_db=line["ring_peak_db"])  # 순위 기준 밖
    set_qtech_raw(store, review, asr_db=line["asr_db"])  # Gate 0 pass가 아니면 대상이 아니다
    assert pipeline.qtech_defects(store, profiles) == {
        **dict.fromkeys(passed, ()),
        hit: ("asr_db", "tail_dropout_ratio"),
    }


def test_qtech_defects_of_an_empty_library_and_without_gate0_calibration(tmp_path):
    store, _ = build_library(tmp_path, specs=[])
    with pytest.raises(ValueError, match="gate0 calibrate"):
        pipeline.qtech_defects(store, pipeline.list_profiles(store))
    write_gate0_thresholds(store)
    assert pipeline.qtech_defects(store, pipeline.list_profiles(store)) == {}


def test_usable_qtech_is_gate0_pass_minus_defects_with_the_rank_submodel_score(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    profiles = pipeline.list_profiles(store)
    # 포함된 앰프 전용 중 Gate 0 pass: needs_review(경계·신호 cab)·amp_cab·pedal은 대상이 아니다
    passed = sorted(
        e.profile_id
        for e in entries
        if e.spec.gear_type == "amp" and e.spec.slope not in (CAB_SLOPE, NEAR_SLOPE)
    )
    at_line, below, lite_only, no_features = passed[:4]
    line = qtech.FAIL_LINE["ring_peak_db"]
    set_qtech_raw(store, at_line, ring_peak_db=line)  # 선과 같으면 걸린다
    set_qtech_raw(store, below, ring_peak_db=float(np.nextafter(line, -np.inf)))
    set_qtech_raw(store, lite_only, mv="0.5", ring_peak_db=line)  # 순위 기준 밖 서브모델
    scalars, arrays = store.load_result(no_features)  # 특징은 읽지 않는다
    del scalars["submodels"][pipeline.RANK_MV]["features"]
    store.save_result(no_features, scalars, arrays)
    got = pipeline.usable_qtech(store, profiles)
    scores = pipeline.qtech_scores(store, profiles)
    want = [p for p in passed if p != at_line]
    assert list(got) == want  # id 정렬 순
    assert got == {p: scores[p][pipeline.RANK_MV].q for p in want}
    assert sorted(scores) == passed  # 결함 캡처도 점수 계산 대상에는 남는다


def test_usable_qtech_needs_the_qtech_calibration_and_is_empty_when_all_are_flagged(tmp_path):
    store, _ = build_library(tmp_path)
    write_gate0_thresholds(store)
    profiles = pipeline.list_profiles(store)
    with pytest.raises(ValueError, match="기술 품질 조정 없음 — `nam-map qtech calibrate`"):
        pipeline.usable_qtech(store, profiles)
    pipeline.calibrate_qtech(store)
    for pid in pipeline.qtech_defects(store, profiles):
        set_qtech_raw(store, pid, asr_db=qtech.FAIL_LINE["asr_db"])
    assert pipeline.usable_qtech(store, profiles) == {}


def test_profiles_status_counts(tmp_path):
    store, entries = build_library(tmp_path)
    profiles = pipeline.list_profiles(store)
    statuses = [p.admission.status for p in profiles]
    assert statuses.count(AdmissionStatus.EXCLUDED) == 1
    assert statuses.count(AdmissionStatus.INCLUDED) == len(entries) - 1


# ---- 기준 IR·캐비넷 IR 세트 ----


def _write_wav(path, h, sr=48000):
    import soundfile as sf

    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, h, sr, subtype="FLOAT")


def test_reference_and_cab_ir_sets(tmp_path):
    irs = gate0.synth_cab_responses(4)
    _write_wav(tmp_path / pipeline.REFERENCE_TONE / "a.wav", irs[0])
    _write_wav(tmp_path / pipeline.REFERENCE_TONE / "b.wav", irs[1])
    _write_wav(tmp_path / "other" / "c.wav", irs[2])
    _write_wav(tmp_path / "long" / "d.wav", np.r_[irs[3], np.zeros(48000 * 2)] + 1e-3)
    ref = pipeline.reference_irs(tmp_path)
    assert len(ref) == 2
    np.testing.assert_allclose(ref[0], irs[0], atol=1e-7)
    included, excluded = pipeline.cab_irs(tmp_path)
    assert (len(included), excluded) == (3, 1)


def test_reference_irs_missing_is_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="82871"):
        pipeline.reference_irs(tmp_path)


def test_a_broken_link_in_the_library_is_a_failed_file_not_a_crash(tmp_path):
    store, entries = build_library(tmp_path)
    link = tmp_path / "lib" / "9999" / "gone.nam"
    link.parent.mkdir()
    link.symlink_to(tmp_path / "nowhere.nam")
    profiles = {p.path: p for p in pipeline.list_profiles(store)}
    assert len(profiles) == len(entries) + 1  # 다른 캡처는 그대로 읽힌다
    adm = profiles[link].admission
    assert (adm.status, adm.reason.split(":")[0]) == (AdmissionStatus.FAILED, "읽기 실패")


# ---- 입력 기준 맞춤 ----


def _nam_file(root, **metadata):
    data = a2_dict(metadata={"gear_type": "amp", **metadata})
    return read_nam(write_nam(root, data, "t1", "a.nam"), root)


def test_measure_file_matches_only_the_features_to_the_reference_input_level(tmp_path):
    irs = gate0.synth_cab_responses(1)
    level = 18.0
    plain, _ = pipeline.measure_file(irs, _nam_file(tmp_path / "plain"))
    nf = _nam_file(tmp_path / "level", input_level_dbu=level)
    got, _ = pipeline.measure_file(irs, nf)
    delta = measure.INPUT_REF_DBU - level
    assert (plain["input_delta_db"], got["input_delta_db"]) == (None, delta)
    assert [pipeline.mv_key(mv) for mv, _ in nf.submodels] == sorted(got["submodels"])
    for mv, model in nf.submodels:
        key = pipeline.mv_key(mv)
        run = partial(runner.run, runner.load_submodel(model))
        rest = {k: v for k, v in plain["submodels"][key].items() if k != "features"}
        want = {**rest, "features": measure.matched_features(run, irs, delta)}
        assert got["submodels"][key] == want
        assert want["features"] != plain["submodels"][key]["features"]


@pytest.mark.parametrize("bad", ["12", float("nan"), float("inf"), True, [12.0]])
def test_measure_file_rejects_an_input_level_that_is_not_a_finite_number(tmp_path, bad):
    nf = replace(_nam_file(tmp_path), metadata={"gear_type": "amp", "input_level_dbu": bad})
    with pytest.raises(ValueError, match="input_level_dbu"):
        pipeline.measure_file(gate0.synth_cab_responses(1), nf)
