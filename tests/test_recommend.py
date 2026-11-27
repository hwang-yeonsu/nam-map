"""추천(계획 3.7): 골든 없음 안내, 방식별 상위 5 형식·값, 숨긴 골든·대리 실측."""

import numpy as np
import pytest
import soundfile as sf
from pipeline_fixtures import build_library, by_name, features_raw, write_gate0_thresholds

from nam_map import archetypes, dsp, pipeline, recommend, render
from nam_map.models import VerificationStatus

W = np.linspace(0.1, 1.0, dsp.N_ERB)


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("rec")
    store, entries = build_library(tmp)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    ir = tmp / "ir.wav"
    sf.write(ir, np.r_[1.0, np.zeros(99)].astype(np.float32), 48000)
    render.set_reference_ir(store, ir)
    return store, entries


def _pass_ids(store):
    return sorted(pipeline.qtech_scores(store, pipeline.list_profiles(store)))


def test_library_is_gate0_pass_amp_with_features(lib):
    store, entries = lib
    lb = recommend.load_library(store, W)
    names = by_name(entries)
    assert lb.ids == _pass_ids(store)
    assert names["cal-near"].profile_id not in lb.ids  # needs_review 제외
    for i, pid in enumerate(lb.ids):
        e = next(e for e in entries if e.profile_id == pid)
        np.testing.assert_array_equal(lb.high[i], features_raw(e.spec, e.index)["high_dim"])
        np.testing.assert_array_equal(lb.base[i], features_raw(e.spec, e.index)["baseline"])


def test_no_golden_raises_golden_required(lib):
    store, _ = lib
    with pytest.raises(recommend.GoldenRequired, match="골든 캡처 지정 필요: Clean_Glassy_Funk"):
        recommend.recommend(store, "Clean_Glassy_Funk", W)


def _tone_members(store, entries, tone):
    ids = set(_pass_ids(store))
    return [e.profile_id for e in entries if e.spec.tone == tone and e.profile_id in ids]


def test_top5_format_and_values_match_direct_computation(lib, tmp_path):
    store, entries = lib
    tone = next(e.spec.tone for e in entries if e.spec.gear_type == "amp")
    goldens = _tone_members(store, entries, tone)[:2]
    for g in goldens:
        archetypes.set_golden(store, "Blues_EoB_Vocal", g)
    try:
        out = recommend.recommend(store, "Blues_EoB_Vocal", W)
    finally:
        for g in goldens:
            archetypes.remove_golden(store, "Blues_EoB_Vocal", g)
    lb = recommend.load_library(store, W)
    pool = [p for p in lb.ids if p not in goldens]
    gi = [lb.ids.index(g) for g in goldens]
    q = {
        p: s["1.0"].q
        for p, s in pipeline.qtech_scores(store, pipeline.list_profiles(store)).items()
    }
    qs = np.array([q[p] for p in lb.ids])
    assert out["reference_goldens"] == goldens
    assert set(out["methods"]) == {"baseline", "high_dim"}
    for method, res in out["methods"].items():
        recs = res["top5"]
        assert [r.rank for r in recs] == [1, 2, 3, 4, 5]
        assert [r.method for r in recs] == [method] * 5
        dists = {}
        for p in pool:
            i = lb.ids.index(p)
            if method == "baseline":
                dists[p] = lb.space.baseline(lb.base[i], lb.base[gi])[0]
            else:
                dists[p] = lb.space.high(lb.high[i], lb.high[gi])[0]
        want = sorted(pool, key=lambda p: (dists[p], p))[:5]
        assert [r.profile_id for r in recs] == want
        for r in recs:
            i = lb.ids.index(r.profile_id)
            assert r.distance == pytest.approx(dists[r.profile_id])
            assert r.q_tech == pytest.approx(q[r.profile_id])
            assert r.q_tech_percentile == pytest.approx(100 * np.mean(qs <= q[r.profile_id]))
            d, br, eq = lb.space.high(lb.high[i], lb.high[gi])
            assert r.delta_eq == eq
            if method == "high_dim":
                assert r.distance_breakdown == pytest.approx(br)
            else:
                assert r.distance_breakdown == pytest.approx(
                    lb.space.baseline(lb.base[i], lb.base[gi])[1]
                )
        assert res["verification"].status is VerificationStatus.NEEDS_USER


def test_golden_that_left_library_blocks_only_its_archetype(lib):
    store, entries = lib
    tones = sorted({e.spec.tone for e in entries if e.spec.gear_type == "amp"})
    stale, other = (
        _tone_members(store, entries, tones[0])[:2],
        _tone_members(store, entries, tones[1])[:2],
    )
    for g in stale:
        archetypes.set_golden(store, "Vintage_Plexi_Roar", g)
    for g in other:
        archetypes.set_golden(store, "Blues_EoB_Vocal", g)
    store.write_state("labels", {stale[0]: "pedal"})  # 지정 뒤 라이브러리에서 빠짐
    try:
        with pytest.raises(ValueError, match="Gate 0 pass"):
            recommend.recommend(store, "Vintage_Plexi_Roar", W)
        out = recommend.recommend(store, "Blues_EoB_Vocal", W)
        assert [len(out["methods"][m]["top5"]) for m in recommend.METHODS] == [5, 5]
        lb = recommend.load_library(store, W)
        res = recommend.hidden_golden(lb, {"V": stale, "B": other})
        assert (res["baseline"]["dropped_goldens"], res["baseline"]["trials"]) == (1, 2)
    finally:
        store.write_state("labels", {})
        for g in stale:
            archetypes.remove_golden(store, "Vintage_Plexi_Roar", g)
        for g in other:
            archetypes.remove_golden(store, "Blues_EoB_Vocal", g)


def test_hidden_golden_leave_one_out_counts(lib):
    store, entries = lib
    lb = recommend.load_library(store, W)
    tones = sorted({e.spec.tone for e in entries if e.spec.gear_type == "amp"})
    groups = {t: _tone_members(store, entries, t) for t in tones[:3]}
    groups["single"] = groups[tones[0]][:1]  # 골든 1개 → 시행 없음
    res = recommend.hidden_golden(lb, groups)
    n = sum(len(v) for v in groups.values() if len(v) >= 2)
    for method in ("baseline", "high_dim"):
        assert res[method]["trials"] == n
        assert res[method]["hits"] == n  # 톤 군집이 뚜렷해 숨긴 구성원이 늘 상위 5
        assert res[method]["rate"] == 1.0


def test_proxy_groups_are_gear_model_with_at_least_three(lib):
    store, entries = lib
    lb = recommend.load_library(store, W)
    groups = recommend.proxy_groups(store, lb)
    ids = set(lb.ids)
    by_tone = {}
    for e in entries:
        if e.profile_id in ids:
            by_tone.setdefault(f"Acme {e.spec.tone}", []).append(e.profile_id)
    assert groups == {k: sorted(v) for k, v in by_tone.items() if len(v) >= 3}


def test_verdicts_need_ten_trials(lib):
    store, _ = lib
    v = recommend.verdicts({"baseline": {"trials": 4, "hits": 4, "rate": 1.0}}, store)
    assert v["baseline"].status is VerificationStatus.NEEDS_USER
    assert v["baseline"].detail.startswith("판정 불가")
