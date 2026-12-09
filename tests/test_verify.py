"""Gate 0 1회 채점(consumed 가드), 리허설 격리, 결함 회귀 배선."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from fixtures import a2_dict, write_nam
from pipeline_fixtures import (
    CAB_SLOPE,
    PASS_SLOPE,
    Spec,
    build_library,
    by_name,
    default_specs,
    fake_defect_measure,
    write_gate0_thresholds,
)

from nam_map import defects, gate0, measure, pipeline, qtech, runner, verify
from nam_map.nam_file import read_nam
from nam_map.store import Store, write_json_atomic


def _scorable_library(tmp_path):
    """기본 라이브러리(amp_cab 2개)에 amp_cab을 채점 최소 표본까지 더한다. 잡힘·놓침 반반."""
    extra = [
        Spec(f"cab-{i}", "cabtone", "amp_cab", slope=CAB_SLOPE if i % 2 else PASS_SLOPE)
        for i in range(gate0.MIN_AMP_CAB - 2)
    ]
    return build_library(tmp_path, default_specs() + extra)


def _scoring_amp(entries):
    return [e for e in entries if e.spec.gear_type == "amp" and e.side == 1]


def _cabs(entries):
    return [e for e in entries if e.spec.gear_type == "amp_cab"]


def _expected_results(entries, th):
    amp, cab = _scoring_amp(entries), _cabs(entries)

    def flagged(e):
        return e.spec.slope < th["theta_slope"] or e.spec.cep > th["theta_cep"]

    return {
        "false_reject_rate": sum(map(flagged, amp)) / len(amp),
        "detection_rate": sum(map(flagged, cab)) / len(cab),
        "n_amp": len(amp),
        "n_amp_cab": len(cab),
        "n_amp_tones": len({e.spec.tone for e in amp}),
        "n_amp_cab_tones": len({e.spec.tone for e in cab}),
        "positive_source": "local_amp_cab",
        "basis": verify.SCORING_BASIS,
    }


def test_gate0_score_refuses_a_small_amp_cab_set_and_consumes_nothing(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    n = len(_cabs(entries))
    with pytest.raises(ValueError, match=f"amp_cab 양성 {n}개 < {gate0.MIN_AMP_CAB}"):
        verify.score_gate0(store)
    assert [p.name for p in store.state_dir.iterdir()] == ["config.json"]  # 소모 기록 없음


def test_gate0_score_once_then_rethreshold_errors(tmp_path):
    store, entries = _scorable_library(tmp_path)
    th = write_gate0_thresholds(store)
    expected = _expected_results(entries, th)
    assert expected["false_reject_rate"] == 1 / len(_scoring_amp(entries))  # score-cab-like
    assert expected["detection_rate"] == 0.5

    assert verify.score_gate0(store) == expected
    consumed_path = store.state_dir / "consumed.json"
    amp_ids = sorted(e.profile_id for e in _scoring_amp(entries))
    cab_ids = sorted(e.profile_id for e in _cabs(entries))
    want_file = {
        "records": [
            {
                "scoring_set_fingerprint": gate0.fingerprint({"amp": amp_ids, "amp_cab": cab_ids}),
                "threshold_fingerprint": gate0.fingerprint(th),
                "profile_ids": sorted(amp_ids + cab_ids),
                "results": expected,
            }
        ]
    }
    assert json.loads(consumed_path.read_text()) == want_file
    # 같은 임계값 → 기록을 그대로 돌려준다
    assert verify.score_gate0(store) == expected

    write_gate0_thresholds(store, theta_slope=-25.0)
    with pytest.raises(gate0.ScoringSetConsumed):
        verify.score_gate0(store)
    # 라벨을 바꿔 세트 구성을 달리해도 겹치는 프로파일이 있으면 막힌다
    store.write_state("labels", {cab_ids[0]: "pedal"})
    with pytest.raises(gate0.ScoringSetConsumed, match="겹치는"):
        verify.score_gate0(store)
    assert json.loads(consumed_path.read_text()) == want_file


def test_scoring_status_reads_only_consumed_record(tmp_path):
    store, entries = _scorable_library(tmp_path)
    th = write_gate0_thresholds(store)
    profiles = pipeline.list_profiles(store)
    assert verify.gate0_scoring_status(store, profiles) == {"status": "not_scored"}
    verify.score_gate0(store)
    assert verify.gate0_scoring_status(store, profiles) == {
        "status": "scored",
        "results": _expected_results(entries, th),
    }
    write_gate0_thresholds(store, theta_slope=-25.0)
    assert verify.gate0_scoring_status(store, profiles) == {
        "status": "consumed",
        "threshold_fingerprint": gate0.fingerprint(th),
    }


def test_gate0_rehearsal_uses_calibration_half_and_never_touches_state(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    irs = gate0.synth_cab_responses(2)
    reh = tmp_path / "rehearsal"
    r = verify.score_gate0(store, rehearsal_dir=reh, real_irs=irs)
    cal_amp = [e for e in entries if e.spec.gear_type == "amp" and e.side == 0]
    assert r["n_amp"] == len(cal_amp)
    assert r["n_amp_cab"] == len(cal_amp) * len(irs)
    assert r["n_amp_tones"] == r["n_amp_cab_tones"] == len({e.spec.tone for e in cal_amp})
    assert r["positive_source"] == "rehearsal_calibration_synthetic"
    assert r["false_reject_rate"] == 1 / len(
        cal_amp
    )  # cal-cab-like 하나(cal-near은 δ 안이지만 θ 밖)
    assert [p.name for p in reh.iterdir()] == ["consumed.json"]
    assert not (store.state_dir / "consumed.json").exists()


def test_gate0_rehearsal_requires_irs(tmp_path):
    store, _ = build_library(tmp_path)
    write_gate0_thresholds(store)
    with pytest.raises(ValueError, match="IR"):
        verify.score_gate0(store, rehearsal_dir=tmp_path / "r", real_irs=[])


# ---- 결함 회귀 ----


@pytest.fixture
def calibrated(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    return store, entries


def _kind_rates():
    hits = {k: [] for k in ("alias", "ring", "gate")}
    for v in defects.VARIANTS:
        hits[v.kind].append(v.name != "gate_0")
    return {k: sum(h) / len(h) for k, h in hits.items()}


def test_defects_normal_set_is_scoring_half_gate0_pass(calibrated, tmp_path):
    store, entries = calibrated
    out = tmp_path / "defects"
    rates = verify.run_defects(store, "scoring", out, fake_defect_measure, workers=2)
    normal = [e for e in _scoring_amp(entries) if e.spec.slope != CAB_SLOPE]
    assert by_name(entries)["score-cab-like"] not in normal
    saved = json.loads((out / verify.NORMAL_SET).read_text())
    assert set(saved["profile_ids"]) == {e.profile_id for e in normal}
    assert saved["half"] == "scoring"

    kind = _kind_rates()
    assert kind == {"alias": 1.0, "ring": 1.0, "gate": 2 / 3}
    assert rates == {
        "regression_overall": 8 / 9,
        "regression_alias": kind["alias"],
        "regression_ring": kind["ring"],
        "regression_gate": kind["gate"],
        "n_profiles": len(normal),
        "n_tones": len({e.spec.tone for e in normal}),
        "n_variants": len(defects.VARIANTS),
        "n_missing": 0,
        "half": "scoring",
        # 가짜 측정은 원본·변형 모두 선 아래다(선 기준 검출은 아래 테스트가 본다)
        **{f"line_{k}": [0.0, 0.0, 0.0] for k in kind},
        "line_base_flagged": 0,
    }
    assert verify.defect_rates(store, out) == rates  # 읽기 시점 재계산도 같은 값


def test_defects_normal_set_fixed_before_measuring(calibrated, tmp_path):
    store, _ = calibrated
    out = tmp_path / "defects"
    verify.run_defects(store, "scoring", out, fake_defect_measure, workers=1)
    write_gate0_thresholds(store, theta_slope=-50.0)  # score-cab-like가 pass로 바뀐다
    pipeline.calibrate_qtech(store)
    with pytest.raises(ValueError, match="정상 세트"):
        verify.run_defects(store, "scoring", out, fake_defect_measure, workers=1)


def _remeasure_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "remeasure_defects.py"
    spec = importlib.util.spec_from_file_location("remeasure_defects", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_fixed_normal_set_is_remeasured_as_recorded_after_the_rule_moves(calibrated, tmp_path):
    store, _ = calibrated
    out = tmp_path / "defects"
    verify.run_defects(store, "scoring", out, fake_defect_measure, workers=1)
    fixed = json.loads((out / verify.NORMAL_SET).read_text(encoding="utf-8"))
    for f in (out / "results").iterdir():  # 결과가 무효가 된 것과 같다(엔진 버전을 올림 등)
        f.unlink()
    write_gate0_thresholds(store, theta_slope=-50.0)  # 지금 규칙으로 고르면 정상 세트가 달라진다
    pipeline.calibrate_qtech(store)
    assert verify.normal_set(store, "scoring") != fixed["profile_ids"]
    records = _remeasure_script().remeasure(store, out, fake_defect_measure, workers=1)
    assert sorted(r.file.profile_id for r in records) == sorted(fixed["profile_ids"])
    assert sorted(p.stem for p in (out / "results").glob("*.json")) == sorted(fixed["profile_ids"])
    assert json.loads((out / verify.NORMAL_SET).read_text(encoding="utf-8")) == fixed


def test_remeasuring_stops_when_a_fixed_capture_left_the_library(calibrated, tmp_path):
    store, _ = calibrated
    out = tmp_path / "defects"
    gone = "0" * 64
    write_json_atomic(out / verify.NORMAL_SET, {"half": "scoring", "profile_ids": [gone]})
    with pytest.raises(ValueError, match=f"라이브러리에 없다.*{gone}"):
        _remeasure_script().remeasure(store, out, fake_defect_measure, workers=1)
    assert [p.name for p in out.iterdir()] == [verify.NORMAL_SET]  # 아무것도 재지 않았다


def test_remeasuring_stops_when_a_fixed_capture_is_no_longer_measured(calibrated, tmp_path):
    store, _ = calibrated
    out = tmp_path / "defects"
    verify.run_defects(store, "scoring", out, fake_defect_measure, workers=1)
    fixed = json.loads((out / verify.NORMAL_SET).read_text(encoding="utf-8"))["profile_ids"]
    # 라벨을 페달로 바꾸면 측정 대상에서 빠진다 — 고정 세트에 빈 곳이 생기니 조용히 넘기지 않는다
    store.write_state("labels", {**(store.read_state("labels") or {}), fixed[0]: "pedal"})
    with pytest.raises(ValueError, match=f"측정 대상에서 빠졌다.*{fixed[0]}"):
        _remeasure_script().remeasure(store, out, fake_defect_measure, workers=1)


def test_defect_rates_missing_results_counted(calibrated, tmp_path):
    store, _ = calibrated
    out = tmp_path / "defects"
    verify.run_defects(store, "calibration", out, fake_defect_measure, workers=1)
    victim = next((out / "results").glob("*.json"))
    victim.unlink()
    r = verify.defect_rates(store, out)
    assert r["n_missing"] == 1
    assert r["half"] == "calibration"


def _write_defect_results(out, rows):
    """`run_defects`가 남기는 모양 그대로: 고정된 정상 세트 + 프로파일별 원본·변형 원시 지표."""
    write_json_atomic(out / verify.NORMAL_SET, {"half": "scoring", "profile_ids": sorted(rows)})
    for pid, (base, variants) in rows.items():
        Store(root=out).save_result(pid, {"base": base, "variants": variants}, {})


def _line_rows(entries):
    """프로파일 둘: 선 바로 아래·같음·위를 강도 0·1·2에 놓은 것과, 원본이 선에 걸린 것."""
    line = qtech.FAIL_LINE
    clean = {**dict.fromkeys(qtech.METRICS, 0.0), **{k: v - 1.0 for k, v in line.items()}}
    a, b = (e.profile_id for e in _scoring_amp(entries)[:2])
    edge, plain = {}, {}
    for v in defects.VARIANTS:
        m = verify.LINE_METRIC[v.kind]
        at = (float(np.nextafter(line[m], -np.inf)), line[m], line[m] + 1.0)[v.strength]
        edge[v.name] = {**clean, m: at}
        # 대상이 아닌 지표가 선을 넘어도 그 종류의 검출로 세지 않는다
        other = next(k for k in line if k != m)
        plain[v.name] = {**clean, other: line[other]}
    return {a: (clean, edge), b: ({**clean, "ring_peak_db": line["ring_peak_db"]}, plain)}


def test_defect_rates_line_detection_per_kind_and_strength(calibrated, tmp_path):
    store, entries = calibrated
    rows = _line_rows(entries)
    _write_defect_results(tmp_path / "d", rows)
    r = verify.defect_rates(store, tmp_path / "d")
    assert verify.LINE_METRIC == {
        "alias": "asr_db",
        "ring": "ring_peak_db",
        "gate": "tail_dropout_ratio",
    }
    for kind, m in verify.LINE_METRIC.items():
        want = [
            sum(v[f"{kind}_{s}"][m] >= qtech.FAIL_LINE[m] for _, v in rows.values()) / len(rows)
            for s in range(3)
        ]
        assert want == [0.0, 0.5, 0.5]  # 한 프로파일만 선 같음·위에서 걸린다
        assert r[f"line_{kind}"] == want
    assert r["line_base_flagged"] == sum(bool(qtech.defects(b)) for b, _ in rows.values()) == 1
    assert (r["n_profiles"], r["n_missing"]) == (len(rows), 0)


def test_defect_rates_line_numbers_when_every_result_is_missing(calibrated, tmp_path):
    store, entries = calibrated
    ids = sorted(e.profile_id for e in _scoring_amp(entries)[:2])
    write_json_atomic(tmp_path / "d" / verify.NORMAL_SET, {"half": "scoring", "profile_ids": ids})
    r = verify.defect_rates(store, tmp_path / "d")
    assert (r["n_missing"], r["line_base_flagged"]) == (len(ids), 0)
    for kind in verify.LINE_METRIC:
        assert [x != x for x in r[f"line_{kind}"]] == [True] * 3  # 잰 것이 없으면 NaN


def test_defect_rates_absent_when_not_run(calibrated, tmp_path):
    store, _ = calibrated
    assert verify.defect_rates(store, tmp_path / "nope") is None


def test_measure_defects_real_model(tmp_path):
    path = write_nam(tmp_path, a2_dict(metadata={"gear_type": "amp", "gear_make": "A"}))
    nf = read_nam(path, tmp_path)
    irs = gate0.synth_cab_responses(2)
    scalars, arrays = verify.measure_defects(irs, nf)
    assert arrays == {}
    (model,) = [m for mv, m in nf.submodels if mv == 1.0]
    outputs = measure.run_stimuli(lambda x: runner.run(runner.load_submodel(model), x))
    base = measure.measure_outputs(outputs, irs)
    assert scalars["base"] == base["qtech"]
    variants = measure.measure_variants(outputs, base["loudness_gain_db"])
    assert scalars["variants"] == {k: v["qtech"] for k, v in variants.items()}
