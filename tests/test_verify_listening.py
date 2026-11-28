"""숨긴 골든·대리·블라인드·Spearman을 상태와 묶는 배선(계획 3.7, M4·M5)."""

import json

import numpy as np
import pytest
import soundfile as sf
from pipeline_fixtures import build_library, write_gate0_thresholds

from nam_map import archetypes, pipeline, recommend, render, verify
from nam_map.models import VerificationStatus

W = np.linspace(0.1, 1.0, 32)


@pytest.fixture
def lib(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    ir, di = tmp_path / "ir.wav", tmp_path / "di.wav"
    sf.write(ir, np.r_[1.0, np.zeros(99)].astype(np.float32), 48000)
    sf.write(di, (0.1 * np.sin(np.arange(4800) / 10)).astype(np.float32), 48000)
    render.set_reference_ir(store, ir)
    render.set_di(store, di)
    lb = recommend.load_library(store, W)
    tone = next(e.spec.tone for e in entries if e.profile_id in lb.ids)
    goldens = [e.profile_id for e in entries if e.spec.tone == tone and e.profile_id in lb.ids]
    for g in goldens[:2]:
        archetypes.set_golden(store, "Blues_EoB_Vocal", g)
    return store, goldens[:2]


def _fake_hidden(trials, rate):
    def f(lb, groups):
        hits = round(rate * trials)
        return {m: {"trials": trials, "hits": hits, "rate": rate} for m in recommend.METHODS}

    return f


def test_hidden_uses_archetype_goldens(lib, monkeypatch):
    store, goldens = lib
    seen = []

    def spy(lb, groups):
        seen.append(groups)
        return _fake_hidden(4, 1.0)(lb, groups)

    monkeypatch.setattr(recommend, "hidden_golden", spy)
    out = verify.hidden(store, W)
    assert seen == [{a.name: [g.profile_id for g in a.goldens] for a in archetypes.load(store)}]
    assert seen[0]["Blues_EoB_Vocal"] == goldens
    assert out["baseline"]["trials"] == 4
    assert out["baseline"]["verification"]["status"] == "미검증(사용자 필요)"


def test_proxy_writes_summary_with_group_sizes(lib, monkeypatch):
    store, _ = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(12, 0.75))
    out = verify.proxy(store, W)
    groups = recommend.proxy_groups(store, recommend.load_library(store, W))
    assert out["n_groups"] == len(groups)
    assert out["group_sizes"] == sorted(len(v) for v in groups.values())
    assert out["baseline"] == {"trials": 12, "hits": 9, "rate": 0.75}
    assert json.loads((store.root / verify.PROXY_FILE).read_text()) == out


def test_blind_make_requires_auto_pass(lib, monkeypatch):
    store, _ = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.6))
    with pytest.raises(ValueError, match="자동 검증"):
        verify.blind_make(store, "baseline", 1, W)


def test_blind_make_and_grade_records(lib, monkeypatch):
    store, goldens = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    ts = verify.blind_make(store, "baseline", 5, W)
    assert verify.blind_make(store, "baseline", 5, W) == ts  # 시드 재현
    assert {t.golden for t in ts.trials} == set(goldens)
    assert {t.recommendation for t in ts.trials}.isdisjoint(goldens)
    assert ts.ir_sha256 == render.reference_ir(store)[1]
    assert ts.di_clips == {"di": render.di_clip(store)[1]}  # 기본 클립 하나뿐인 라이브러리
    assert verify.load_blind(store, "baseline") == ts
    answers = [t.recommendation for t in ts.trials[:7]] + [
        next(o for o in t.options if o != t.recommendation) for t in ts.trials[7:]
    ]
    g = verify.blind_grade(store, "baseline", answers)
    assert (g.n_correct, g.passed) == (7, True)
    rec = [r for r in store.read_state("listening") if r["kind"] == "blind_grade"]
    assert [(r["method"], r["n_correct"], r["ir_sha256"]) for r in rec] == [
        ("baseline", 7, ts.ir_sha256)
    ]
    status = recommend.verdicts(_fake_hidden(10, 0.7)(None, None), store)["baseline"].status
    assert status.value == "통과"


def test_blind_make_reads_gain_from_catalog_not_nam_files(lib, monkeypatch):
    import nam_map.nam_file as nam_file_mod

    store, _ = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    expected = verify.blind_make(store, "baseline", 5, W)

    def boom(*a, **kw):
        raise AssertionError("카탈로그 밖에서 .nam을 다시 읽었다")

    for mod in (nam_file_mod, pipeline, recommend, verify):
        monkeypatch.setattr(mod, "read_nam", boom, raising=False)
    assert verify.blind_make(store, "baseline", 5, W) == expected


def _set_other_ir(store, tmp_path):
    other = tmp_path / "ir2.wav"
    sf.write(other, np.r_[0.5, np.zeros(99)].astype(np.float32), 48000)
    render.set_reference_ir(store, other)


def test_new_trial_set_voids_earlier_blind_grade(lib, monkeypatch):
    store, _ = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    ts = verify.blind_make(store, "baseline", 5, W)
    verify.blind_grade(store, "baseline", [t.recommendation for t in ts.trials])
    hidden = _fake_hidden(10, 0.7)(None, None)
    assert recommend.verdicts(hidden, store)["baseline"].status is VerificationStatus.PASSED
    verify.blind_make(store, "baseline", 6, W)  # 다른 시행 → 이전 grade는 이 시행의 것이 아니다
    assert recommend.verdicts(hidden, store)["baseline"].status is VerificationStatus.NEEDS_USER


def test_same_seed_remake_keeps_the_grade(lib, monkeypatch):
    store, _ = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    ts = verify.blind_make(store, "baseline", 5, W)
    verify.blind_grade(store, "baseline", [t.recommendation for t in ts.trials])
    verify.blind_make(store, "baseline", 5, W)  # 같은 시행(바이트 동일)
    hidden = _fake_hidden(10, 0.7)(None, None)
    assert recommend.verdicts(hidden, store)["baseline"].status is VerificationStatus.PASSED


def test_blind_answer_refuses_after_reference_ir_changed(lib, tmp_path, monkeypatch):
    store, _ = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    verify.blind_make(store, "baseline", 5, W)
    _set_other_ir(store, tmp_path)
    with pytest.raises(ValueError, match="기준 IR"):
        verify.blind_answer(store, "baseline", 0, 0)
    assert verify.blind_answers(store, "baseline") == []


def test_blind_grade_refuses_after_a_recorded_clip_changed(lib, tmp_path, monkeypatch):
    store, _ = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    ts = verify.blind_make(store, "baseline", 5, W)
    di = tmp_path / "di.wav"  # 시행에 기록된 기본 클립의 내용을 바꾸고 다시 설정한다
    sf.write(di, (0.2 * np.sin(np.arange(4800) / 7)).astype(np.float32), 48000)
    render.set_di(store, di)
    with pytest.raises(ValueError, match="DI 클립 'di'"):
        verify.blind_grade(store, "baseline", [t.recommendation for t in ts.trials])
    assert [r for r in store.read_state("listening") or [] if r["kind"] == "blind_grade"] == []


def _clip(store, name, step):
    path = store.root / "di" / f"{name}.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, (0.3 * np.sin(np.arange(4800) / step)).astype(np.float32), 48000)
    return path


def test_blind_trials_record_every_clip_and_accept_clips_added_later(lib, monkeypatch):
    store, _ = lib
    riff = _clip(store, "riff", 5)
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    ts = verify.blind_make(store, "baseline", 5, W)
    assert ts.di_clips == {n: render.di_clip(store, n)[1] for n in ("di", "riff")}
    _clip(store, "late", 3)
    assert verify.require_trial_inputs(store, ts, "late") is None  # 시행 뒤 추가된 클립
    assert verify.require_trial_inputs(store, ts, "riff") is None
    sf.write(riff, (0.1 * np.sin(np.arange(4800) / 5)).astype(np.float32), 48000)
    with pytest.raises(ValueError, match="DI 클립 'riff'"):
        verify.require_trial_inputs(store, ts, "riff")  # 기록된 클립의 내용이 바뀌었다
    assert verify.require_trial_inputs(store, ts) is None  # 기본 클립은 그대로


def test_blind_answer_checks_the_clip_it_was_given(lib, monkeypatch):
    store, _ = lib
    riff = _clip(store, "riff", 5)
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    verify.blind_make(store, "baseline", 5, W)
    sf.write(riff, (0.1 * np.sin(np.arange(4800) / 5)).astype(np.float32), 48000)
    with pytest.raises(ValueError, match="DI 클립 'riff'"):
        verify.blind_answer(store, "baseline", 0, 0, "riff")
    assert verify.blind_answers(store, "baseline") == []
    assert verify.blind_answer(store, "baseline", 0, 0) is None  # 기본 클립으로는 받는다
    assert len(verify.blind_answers(store, "baseline")) == 1


def test_spearman_refuses_after_reference_ir_changed(lib, tmp_path):
    store, _ = lib
    sample = verify.qtech_sample(store, seed=3)
    _set_other_ir(store, tmp_path)
    with pytest.raises(ValueError, match="기준 IR"):
        verify.qtech_spearman(store, list(range(1, len(sample) + 1)))
    assert [r for r in store.read_state("listening") or [] if r["kind"] == "qtech_spearman"] == []


def test_blind_make_ignores_goldens_that_left_the_library(lib, monkeypatch):
    store, goldens = lib
    lb = recommend.load_library(store, W)
    group = {p.profile_id: p.group_key for p in pipeline.list_profiles(store)}
    others = [i for i in lb.ids if group[i] != group[goldens[0]]][:2]
    for g in others:
        archetypes.set_golden(store, "Vintage_Plexi_Roar", g)
    store.write_state("labels", {others[0]: "pedal"})  # 지정 뒤 라이브러리에서 빠짐
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    ts = verify.blind_make(store, "baseline", 5, W)
    assert {t.golden for t in ts.trials} == {*goldens, others[1]}  # 낡은 골든 others[0]은 빠진다


def test_blind_grade_without_trials_is_error(lib):
    store, _ = lib
    with pytest.raises(FileNotFoundError):
        verify.blind_grade(store, "high_dim", ["a" * 64] * 10)


def test_qtech_sample_and_spearman(lib):
    store, _ = lib
    sample = verify.qtech_sample(store, seed=3)
    assert len(set(sample)) == len(sample) == 15
    assert verify.load_qtech_sample(store) == sample
    scores = pipeline.qtech_scores(store, pipeline.list_profiles(store))
    q = {p: s["1.0"].q for p, s in scores.items()}
    best_first = sorted(sample, key=lambda p: -q[p])
    ranks = [best_first.index(p) + 1 for p in sample]  # 사용자 순위가 Q_tech와 완전 일치
    assert verify.qtech_spearman(store, ranks) == pytest.approx(1.0)
    (rec,) = [r for r in store.read_state("listening") if r["kind"] == "qtech_spearman"]
    assert (rec["rho"], rec["n"]) == (pytest.approx(1.0), 15)
    with pytest.raises(ValueError):
        verify.qtech_spearman(store, ranks[:-1])


def test_old_format_trial_file_asks_for_a_remake(lib, monkeypatch):
    store, _ = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    old = verify.blind_make(store, "baseline", 5, W).model_dump(mode="json")
    old["di_sha256"] = old.pop("di_clips")["di"]  # 클립 선택 이전 형식
    (store.state_dir / "blind_baseline.json").write_text(json.dumps(old))
    with pytest.raises(ValueError, match="blind-make --method baseline"):
        verify.load_blind(store, "baseline")


def test_tenth_answer_is_graded_with_the_clip_it_was_given(lib, tmp_path, monkeypatch):
    store, _ = lib
    _clip(store, "riff", 5)
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    ts = verify.blind_make(store, "baseline", 5, W)
    for i in range(9):
        verify.blind_answer(store, "baseline", i, 0, "riff")
    di = tmp_path / "di.wav"  # 기본 클립만 바뀐다 — riff로 들은 채점과는 상관없다
    sf.write(di, (0.2 * np.sin(np.arange(4800) / 7)).astype(np.float32), 48000)
    render.set_di(store, di)
    g = verify.blind_answer(store, "baseline", 9, 0, "riff")
    assert g.n_correct == sum(t.options[0] == t.recommendation for t in ts.trials)
