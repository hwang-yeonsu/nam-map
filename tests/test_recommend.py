"""추천(계획 3.7): 골든 없음 안내, 방식별 상위 5 형식·값, 숨긴 골든·대리 실측."""

import numpy as np
import pytest
import soundfile as sf
from pipeline_fixtures import (
    build_library,
    by_name,
    features_raw,
    set_qtech_raw,
    write_gate0_thresholds,
)

from nam_map import archetypes, dsp, pipeline, qtech, recommend, render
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


def test_library_leaves_out_defect_captures_but_keeps_their_score(tmp_path):
    store, _ = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    passed = _pass_ids(store)
    bad = passed[3]
    set_qtech_raw(store, bad, ring_peak_db=qtech.FAIL_LINE["ring_peak_db"])
    lb = recommend.load_library(store, W)
    assert lb.ids == [p for p in passed if p != bad]
    assert (len(lb.high), len(lb.base), len(lb.q)) == (len(passed) - 1,) * 3
    assert _pass_ids(store) == passed  # 점수 계산 대상은 그대로다
    with pytest.raises(ValueError, match="결함 검사 통과"):
        lb.index([bad])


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


@pytest.fixture
def loo_calls(monkeypatch):
    """숨긴 골든 계산(eq=False 순위)만 센다. 캐시는 테스트마다 비운다."""
    monkeypatch.setattr(recommend, "_HIDDEN_CACHE", {})
    n = {"loo": 0}
    real = recommend.ranked

    def counting(lb, golden_ids, pool, method, eq=True):
        n["loo"] += not eq
        return real(lb, golden_ids, pool, method, eq)

    monkeypatch.setattr(recommend, "ranked", counting)
    return n


def _two_tone_groups(store, entries):
    tones = sorted({e.spec.tone for e in entries if e.spec.gear_type == "amp"})
    return {t: _tone_members(store, entries, t)[:2] for t in tones[:2]}


def test_hidden_golden_is_computed_once_for_same_inputs(lib, loo_calls):
    store, entries = lib
    lb = recommend.load_library(store, W)
    groups = _two_tone_groups(store, entries)
    first = recommend.hidden_golden(lb, groups)
    n = loo_calls["loo"]
    assert n == len(recommend.METHODS) * sum(len(v) for v in groups.values())
    second = recommend.hidden_golden(recommend.load_library(store, W), groups)
    assert second == first
    assert loo_calls["loo"] == n


@pytest.mark.parametrize("extra_keys", [0, 4])
def test_hidden_golden_cache_is_safe_under_concurrent_requests(monkeypatch, extra_keys):
    """같은 입력의 동시 요청은 한 번만 계산한다. 퇴출이 겹쳐도 예외가 없고 크기가 유지된다."""
    import threading
    import time
    from types import SimpleNamespace

    monkeypatch.setattr(recommend, "_HIDDEN_CACHE", {})
    computed = []

    def slow(lb, groups):
        time.sleep(0.02)  # 경쟁 구간을 넓힌다
        computed.append(next(iter(groups)))
        return {"baseline": {"trials": 0}}

    monkeypatch.setattr(recommend, "_hidden_golden", slow)
    lb = SimpleNamespace(
        high=np.zeros((2, 3)), base=np.zeros((2, 3)), ids=["a", "b"],
        space=SimpleNamespace(prec_lin_w=np.eye(2)),
    )  # fmt: skip
    n_keys = recommend._HIDDEN_CACHE_MAX + extra_keys
    errors = []
    barrier = threading.Barrier(n_keys * 3)

    def call(k):
        barrier.wait()
        try:
            recommend.hidden_golden(lb, {f"g{k}": ["a"]})
        except Exception as e:  # noqa: BLE001 — 어떤 예외든 실패로 센다
            errors.append(e)

    threads = [threading.Thread(target=call, args=(i % n_keys,)) for i in range(n_keys * 3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    assert len(recommend._HIDDEN_CACHE) == recommend._HIDDEN_CACHE_MAX
    if not extra_keys:  # 퇴출이 없으면 키마다 정확히 한 번
        assert sorted(computed) == sorted(f"g{k}" for k in range(n_keys))


def test_hidden_golden_cache_returns_copies(lib, loo_calls):
    store, entries = lib
    lb = recommend.load_library(store, W)
    groups = _two_tone_groups(store, entries)
    first = recommend.hidden_golden(lb, groups)
    want = {m: dict(v) for m, v in first.items()}
    first["baseline"]["hits"] = -1
    assert recommend.hidden_golden(lb, groups) == want


def test_hidden_golden_recomputes_when_goldens_or_weights_change(lib, loo_calls):
    store, entries = lib
    lb = recommend.load_library(store, W)
    groups = _two_tone_groups(store, entries)
    recommend.hidden_golden(lb, groups)
    n = loo_calls["loo"]
    one_tone = dict(list(groups.items())[:1])
    recommend.hidden_golden(lb, one_tone)  # 골든 구성이 다르다
    assert loo_calls["loo"] > n
    n = loo_calls["loo"]
    other_w = recommend.load_library(store, W[::-1].copy())  # 대역 가중이 다르다
    recommend.hidden_golden(other_w, groups)
    assert loo_calls["loo"] > n


def test_hidden_golden_recomputes_when_library_changes(lib, loo_calls):
    store, entries = lib
    groups = _two_tone_groups(store, entries)
    recommend.hidden_golden(recommend.load_library(store, W), groups)
    n = loo_calls["loo"]
    ids = set(_pass_ids(store))
    drop = next(
        e.profile_id
        for e in entries
        if e.spec.tone not in groups and e.spec.gear_type == "amp" and e.profile_id in ids
    )
    store.write_state("labels", {drop: "pedal"})  # 라이브러리에서 한 개가 빠진다
    try:
        recommend.hidden_golden(recommend.load_library(store, W), groups)
    finally:
        store.write_state("labels", {})
    assert loo_calls["loo"] > n


def test_recommend_twice_reuses_hidden_golden_and_gives_same_result(lib, loo_calls):
    store, entries = lib
    tone = next(e.spec.tone for e in entries if e.spec.gear_type == "amp")
    goldens = _tone_members(store, entries, tone)[:2]
    for g in goldens:
        archetypes.set_golden(store, "Blues_EoB_Vocal", g)
    try:
        first = recommend.recommend(store, "Blues_EoB_Vocal", W)
        n = loo_calls["loo"]
        assert n == len(recommend.METHODS) * len(goldens)
        second = recommend.recommend(store, "Blues_EoB_Vocal", W)
    finally:
        for g in goldens:
            archetypes.remove_golden(store, "Blues_EoB_Vocal", g)
    assert loo_calls["loo"] == n
    assert second == first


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


def _forbid_nam_reads(monkeypatch):
    """카탈로그에 이미 있는 .nam은 어느 모듈에서도 다시 파싱하면 안 된다."""
    import nam_map.nam_file as nam_file_mod
    from nam_map import verify

    def boom(*a, **kw):
        raise AssertionError("카탈로그 밖에서 .nam을 다시 읽었다")

    for mod in (nam_file_mod, pipeline, recommend, verify):
        monkeypatch.setattr(mod, "read_nam", boom, raising=False)


def test_proxy_groups_use_catalog_metadata_not_rereads(lib, monkeypatch):
    store, _ = lib
    lb = recommend.load_library(store, W)
    expected = recommend.proxy_groups(store, lb)
    _forbid_nam_reads(monkeypatch)
    assert recommend.proxy_groups(store, lb) == expected


def test_hidden_golden_counts_a_miss_when_the_hidden_one_is_far(lib):
    store, entries = lib
    lb = recommend.load_library(store, W)
    tones = sorted({e.spec.tone for e in entries if e.spec.gear_type == "amp"})
    a = _tone_members(store, entries, tones[0])[0]
    b = _tone_members(store, entries, tones[-1])[0]
    res = recommend.hidden_golden(lb, {"mixed": [a, b]})  # 서로 다른 톤 → 숨긴 쪽이 상위 5 밖
    for method in recommend.METHODS:
        assert (res[method]["trials"], res[method]["hits"], res[method]["rate"]) == (2, 0, 0.0)


def test_verdicts_need_ten_trials(lib):
    store, _ = lib
    v = recommend.verdicts({"baseline": {"trials": 4, "hits": 4, "rate": 1.0}}, store)
    assert v["baseline"].status is VerificationStatus.NEEDS_USER
    assert v["baseline"].detail.startswith("판정 불가")
