"""요구사항 기준 추천(ranking): 의미 등급 → 소리 점수 서열과 태그 state."""

import json
from dataclasses import replace

import numpy as np
import pytest
import soundfile as sf
from pipeline_fixtures import build_library, set_features, set_qtech_raw, write_gate0_thresholds
from pydantic import ValidationError

from nam_map import archetypes, dsp, features, pipeline, qtech, ranking, render

IX = {n: i for i, n in enumerate(features.NAMES)}
LIN = features.BLOCKS["lin"]
EDGES = dsp.erb_band_edges()
CENTERS = np.sqrt(EDGES[:-1] * EDGES[1:])
BANDS = {  # 설계서 §4.3 아키타입 특징이 가리키는 대역(Hz)
    "low": (60, 150),
    "lowmid": (300, 630),
    "mid750": (620, 1000),
    "upmid": (1500, 3400),
    "bite": (2500, 4300),
    "air": (6000, 11500),
}
M80 = "80s_HardRock_Crunch"  # 특징: 어퍼미드가 클수록, 팜뮤트 저역 감쇠가 빠를수록(값이 작을수록)
STRAY = "f" * 64  # 라이브러리에 없는 프로파일


def _mask(lo, hi):
    return (CENTERS >= lo) & (CENTERS <= hi)


def _m80_sound(upmid_db: float, palm: float) -> np.ndarray:
    v = np.zeros(len(features.NAMES))
    lin = np.zeros(LIN.stop - LIN.start)
    lin[_mask(*BANDS["upmid"])] = upmid_db
    v[LIN] = lin
    v[IX["dyn_60-250Hz_palm_decay_log10tau"]] = palm
    return v


@pytest.fixture
def lib(tmp_path):
    store, _ = build_library(tmp_path)
    write_gate0_thresholds(store)
    defects = pipeline.qtech_defects(store, pipeline.list_profiles(store))
    return store, sorted(defects)


def _defects(store):
    return pipeline.qtech_defects(store, pipeline.list_profiles(store))


def _tag(tier, archetype=M80, why="근거"):
    return {"archetype": archetype, "tier": tier, "why": why}


def _write(store, entries):
    """entries: {profile_id: (보이는 이름, [태그])}."""
    data = {pid: {"label": label, "tags": tags} for pid, (label, tags) in entries.items()}
    store.write_state("tags", data)


# ---- Metric ----


def test_descriptors_sum_the_harmonics_and_ignore_overall_level():
    v = np.zeros(len(features.NAMES))
    levels = {-30: -40.0, -20: -30.0, -10: -20.0, -3: -10.0}
    for lv, db in levels.items():
        for k in features.HARM_ORDERS:
            v[IX[f"harm_{lv}dB_h{k}"]] = db
    # 그대로 옮기는 값(2026-12-09 새 기준 앰프 톤으로 확인한 아키타입 특징 항목 포함)
    direct = {
        "palm_low": "dyn_60-250Hz_palm_decay_log10tau",
        "palm_upmid": "dyn_1000-4000Hz_palm_decay_log10tau",
        "palm_high": "dyn_4000-12000Hz_palm_decay_log10tau",
    }
    for i, name in enumerate(direct.values()):
        v[IX[name]] = -1.5 + 0.25 * i
    # 1 dB 세게 칠 때 소리 중심이 한 옥타브 내려가면(−1 oct/dB) 주파수가 절반: −50 %/dB
    v[IX["touch_chord_centroid_shift"]] = -1.0
    v[LIN] = 3.0  # 평탄한 응답: 음량이 어떻든 모양은 0이다
    d = ranking.descriptors(v)
    n = len(features.HARM_ORDERS)
    even, odd = len(features.HARM_ORDERS[0::2]), len(features.HARM_ORDERS[1::2])
    assert {f"thd{lv}": d[f"thd{lv}"] for lv in levels} == pytest.approx(
        {f"thd{lv}": db + 10 * np.log10(n) for lv, db in levels.items()}
    )
    # 모든 배음이 같은 크기면 짝·홀 차이는 개수 차이뿐이다
    assert (d["even_odd-20"], d["even_odd-10"]) == pytest.approx((10 * np.log10(even / odd),) * 2)
    assert {k: d[k] for k in direct} == {k: float(v[IX[n]]) for k, n in direct.items()}
    assert d["touch_chord"] == pytest.approx(-50.0)
    assert {k: d[k] for k in BANDS} == pytest.approx(dict.fromkeys(BANDS, 0.0))
    # 둘 이상을 섞던 아키타입 특징 항목이 Metric 하나가 된다
    assert d["thd_max"] == max(d[f"thd{lv}"] for lv in levels)
    assert d["drive_slope"] == pytest.approx(d["thd-10"] - d["thd-30"])
    assert d["even_odd_avg"] == pytest.approx((d["even_odd-20"] + d["even_odd-10"]) / 2)
    harm = [f"thd{lv}" for lv in levels] + ["thd_max", "drive_slope"]
    eo = ["even_odd-20", "even_odd-10", "even_odd_avg"]
    assert sorted(ranking.DESCRIPTORS) == sorted([*harm, *eo, *direct, "touch_chord", *BANDS])


@pytest.mark.parametrize("band", sorted(BANDS))
def test_descriptors_read_each_band_against_the_100_to_6000_hz_level(band):
    lin = np.zeros(LIN.stop - LIN.start)
    lin[_mask(*BANDS[band])] = 6.0
    v = np.zeros(len(features.NAMES))
    v[LIN] = lin
    shape = lin - lin[_mask(100, 6000)].mean()
    want = {k: float(shape[_mask(*r)].mean()) for k, r in BANDS.items()}
    assert _mask(*BANDS[band]).sum() >= 1  # 그 대역에 ERB 밴드가 있다
    assert {k: ranking.descriptors(v)[k] for k in BANDS} == pytest.approx(want)


@pytest.mark.parametrize("bad", [np.zeros(95), np.r_[np.zeros(95), np.nan]])
def test_descriptors_reject_a_malformed_feature_vector(bad):
    with pytest.raises(ValueError, match="96"):
        ranking.descriptors(bad)


def test_every_seed_archetype_has_a_signature_of_known_descriptors():
    sig = {a.name: a.signature for a in archetypes.seeds()}
    assert sorted(sig) == sorted(archetypes.SEED_NAMES)
    assert all(len(terms) >= 2 for terms in sig.values())
    assert {t.descriptor for terms in sig.values() for t in terms} <= set(ranking.DESCRIPTORS)


# ---- 서열 ----


def test_rank_puts_the_semantic_tier_first_then_the_sound_score(lib):
    store, ids = lib
    core, a, b, c = ids[:4]
    sounds = {core: (0.0, 0.0), a: (1.0, -1.0), b: (2.0, -2.0), c: (3.0, -3.0)}  # 뒤로 갈수록 맞다
    for pid, sound in sounds.items():
        set_features(store, pid, _m80_sound(*sound))
    _write(
        store,
        {
            core: ("JCM800", [_tag("핵심", why="기준 회로")]),
            a: ("amp a", [_tag("계열")]),
            b: ("amp b", [_tag("계열")]),
            c: ("amp c", [_tag("계열"), _tag("약함", archetype="Blues_EoB_Vocal")]),
        },
    )
    out = ranking.rank(store, M80, _defects(store))
    labels = tuple(t.label for t in archetypes.get(store, M80).signature)
    assert (out.archetype, out.terms, out.stale) == (M80, labels, 0)
    # 점수 = 두 아키타입 특징 항목의 후보 내 백분위 평균. 이 데이터에서는 두 항목의 순서가 같다
    by_sound = sorted(sounds, key=lambda p: sounds[p][0])
    fit = {p: round(100 * (i + 1) / len(sounds), 1) for i, p in enumerate(by_sound)}
    assert [(r.rank, r.profile_id, r.label, r.tier, r.fit) for r in out.rows] == [
        (1, core, "JCM800", "핵심", fit[core]),  # 점수가 가장 낮아도 등급이 먼저다
        (2, c, "amp c", "계열", fit[c]),
        (3, b, "amp b", "계열", fit[b]),
        (4, a, "amp a", "계열", fit[a]),
    ]
    assert [(r.why, r.defects, r.golden) for r in out.rows] == [("기준 회로", (), False)] + [
        ("근거", (), False)
    ] * 3
    # 다른 아키타입에는 그 태그가 붙은 캡처만 나온다(한 캡처가 여러 아키타입에 있어도 된다)
    blues = ranking.rank(store, "Blues_EoB_Vocal", _defects(store))
    assert [(r.rank, r.profile_id, r.tier) for r in blues.rows] == [(1, c, "약함")]


def test_rank_averages_the_terms_and_breaks_ties_by_label(lib):
    store, ids = lib
    x, y = ids[:2]
    set_features(store, x, _m80_sound(1.0, -1.0))  # 어퍼미드는 낮고 팜뮤트 감쇠는 빠르다
    set_features(store, y, _m80_sound(2.0, 0.0))  # 반대
    _write(store, {x: ("zeta", [_tag("계열")]), y: ("alpha", [_tag("계열")])})
    out = ranking.rank(store, M80, _defects(store))
    assert [(r.rank, r.label, r.fit) for r in out.rows] == [(1, "alpha", 75.0), (2, "zeta", 75.0)]


def test_rank_lists_a_defect_capture_last_without_a_rank_or_score(lib):
    store, ids = lib
    bad, ok, best = ids[:3]
    for pid, sound in ((bad, (9.0, -9.0)), (ok, (1.0, -1.0)), (best, (2.0, -2.0))):
        set_features(store, pid, _m80_sound(*sound))
    set_qtech_raw(store, bad, tail_dropout_ratio=qtech.FAIL_LINE["tail_dropout_ratio"])
    _write(store, {p: (p[:4], [_tag("핵심" if p == bad else "계열")]) for p in (bad, ok, best)})
    out = ranking.rank(store, M80, _defects(store))
    # 결함 캡처는 점수 모집단에도 들지 않는다: 남은 둘이 50, 100이다
    assert [(r.rank, r.profile_id, r.fit, r.defects) for r in out.rows] == [
        (1, best, 100.0, ()),
        (2, ok, 50.0, ()),
        (None, bad, None, ("tail_dropout_ratio",)),
    ]
    assert ranking.counts(store, _defects(store))[M80] == len([bad, ok, best])


def test_rank_marks_goldens_and_keeps_them_in_the_list(lib, tmp_path):
    store, ids = lib
    a, b = ids[:2]
    set_features(store, a, _m80_sound(1.0, -1.0))
    set_features(store, b, _m80_sound(2.0, -2.0))
    _write(store, {a: ("a", [_tag("계열")]), b: ("b", [_tag("계열")])})
    sf.write(tmp_path / "ir.wav", np.r_[1.0, np.zeros(99)].astype(np.float32), 48000)
    render.set_reference_ir(store, tmp_path / "ir.wav")
    before = ranking.rank(store, M80, _defects(store))
    archetypes.set_golden(
        store, M80, a
    )  # 점수가 낮은 쪽을 골든으로 — 골든이 순서에 끼어들면 위로 온다
    out = ranking.rank(store, M80, _defects(store))
    assert [(r.rank, r.profile_id, r.golden) for r in out.rows] == [(1, b, False), (2, a, True)]
    # 골든 지정은 순위도 점수도 바꾸지 않는다
    assert [(r.rank, r.profile_id, r.fit) for r in out.rows] == [
        (r.rank, r.profile_id, r.fit) for r in before.rows
    ]


def test_rank_skips_tags_of_captures_that_left_the_library_and_counts_them(lib):
    store, ids = lib
    set_features(store, ids[0], _m80_sound(1.0, -1.0))
    _write(store, {ids[0]: ("here", [_tag("계열")]), STRAY: ("gone", [_tag("핵심")])})
    out = ranking.rank(store, M80, _defects(store))
    assert ([(r.rank, r.label) for r in out.rows], out.stale) == ([(1, "here")], 1)
    assert ranking.counts(store, _defects(store))[M80] == 1


def test_rank_for_an_archetype_without_a_signature_orders_by_tier_then_label(lib):
    store, ids = lib
    archetypes.add(store, "Britpop_Wall", "Oasis")
    tiers = {ids[0]: ("b", "약함"), ids[1]: ("z", "핵심"), ids[2]: ("a", "약함")}
    _write(
        store, {p: (label, [_tag(t, archetype="Britpop_Wall")]) for p, (label, t) in tiers.items()}
    )
    out = ranking.rank(store, "Britpop_Wall", _defects(store))
    assert out.terms == ()
    assert [(r.rank, r.label, r.tier, r.fit) for r in out.rows] == [
        (1, "z", "핵심", None),
        (2, "a", "약함", None),
        (3, "b", "약함", None),
    ]


def _signature(*terms):
    return [{"label": d, "descriptor": d, "prefer": p} for d, p in terms]


@pytest.mark.parametrize("prefer", ["high", "low"])
def test_a_new_archetype_scores_by_the_signature_it_was_given(lib, prefer):
    store, ids = lib
    archetypes.add(store, "Britpop_Wall", "Oasis")
    ranking.set_signature(store, "Britpop_Wall", _signature(("upmid", prefer)))
    upmid = {ids[0]: 1.0, ids[1]: 3.0, ids[2]: 2.0}
    for pid, db in upmid.items():
        set_features(store, pid, _m80_sound(db, 0.0))
    tag = [_tag("계열", archetype="Britpop_Wall")]
    _write(store, {p: (f"amp {i}", tag) for i, p in enumerate(upmid)})
    out = ranking.rank(store, "Britpop_Wall", _defects(store))
    order = sorted(upmid, key=upmid.get, reverse=prefer == "high")  # 맞는 쪽이 앞
    assert out.terms == ("upmid",)
    assert [(r.profile_id, r.fit) for r in out.rows] == [
        (p, round(100 * (len(order) - i) / len(order), 1)) for i, p in enumerate(order)
    ]


def test_an_empty_signature_clears_the_sound_score(lib):
    store, ids = lib
    ranking.set_signature(store, M80, [])
    _write(store, {ids[0]: ("a", [_tag("계열")])})
    out = ranking.rank(store, M80, _defects(store))
    assert (out.terms, [(r.fit, r.term_pct) for r in out.rows]) == ((), [(None, ())])
    assert ranking.spread(store, M80, _defects(store)).strips == []


def test_rank_gives_each_terms_percentile_and_the_score_is_their_mean(lib):
    store, ids = lib
    *pids, bad = ids[:7]
    # 어퍼미드 클수록, palm 작을수록 맞다. 첫 캡처는 백분위 16.7·50 — 반올림한 값의 평균이면
    # 33.4, 반올림 전 값의 평균이면 33.3이다
    sounds = dict(
        zip(
            pids,
            [(1.0, -3.0), (2.0, -1.0), (3.0, -2.0), (4.0, -4.0), (5.0, -5.0), (6.0, -6.0)],
            strict=True,
        )
    )
    for pid, sound in sounds.items():
        set_features(store, pid, _m80_sound(*sound))
    set_qtech_raw(store, bad, tail_dropout_ratio=qtech.FAIL_LINE["tail_dropout_ratio"])
    _write(store, {p: (p[:4], [_tag("계열")]) for p in [*sounds, bad]})
    out = ranking.rank(store, M80, _defects(store))

    def pct(key):
        order = sorted(sounds, key=key)
        return {p: 100 * (i + 1) / len(order) for i, p in enumerate(order)}

    upmid, palm = pct(lambda p: sounds[p][0]), pct(lambda p: -sounds[p][1])
    # 항목별 백분위는 반올림하지 않는다(화면이 자릿수를 정한다)
    assert {r.profile_id: r.term_pct for r in out.rows} == {
        **{p: pytest.approx((upmid[p], palm[p])) for p in sounds},
        bad: (),  # 결함 캡처는 점수가 없다
    }
    # 점수는 반올림 전 백분위의 평균이다
    assert {r.profile_id: r.fit for r in out.rows} == {
        **{p: round((upmid[p] + palm[p]) / 2, 1) for p in sounds},
        bad: None,
    }
    assert (round(upmid[pids[0]], 1), palm[pids[0]]) == (16.7, 50.0)  # 두 평균이 갈리는 캡처


def _lead(core, none):
    """핵심이 태그 없음보다 클 확률(%) — 같으면 반."""
    wins = [1.0 if c > u else 0.5 if c == u else 0.0 for c in core for u in none]
    return 100 * sum(wins) / len(wins)


def test_spread_places_every_sound_capture_by_its_tier_on_each_term(lib):
    store, ids = lib
    vectors = {p: _m80_sound(float(i % 5), -float(i % 3)) for i, p in enumerate(ids)}
    for pid, v in vectors.items():
        set_features(store, pid, v)
    core, family, weak, other, bad = ids[:5]
    set_qtech_raw(store, bad, tail_dropout_ratio=qtech.FAIL_LINE["tail_dropout_ratio"])
    _write(
        store,
        {
            core: ("c", [_tag("핵심")]),
            ids[5]: ("c2", [_tag("핵심")]),
            family: ("f", [_tag("계열")]),
            weak: ("w", [_tag("약함")]),
            other: ("o", [_tag("핵심", archetype="Blues_EoB_Vocal")]),  # 이 아키타입에는 태그 없음
            ids[6]: ("n", []),  # 어느 아키타입에도 안 맞는다고 본 캡처
            bad: ("b", [_tag("핵심")]),  # 결함 캡처는 띠에 없다
        },
    )
    defects = _defects(store)
    sound = sorted(p for p, d in defects.items() if not d)
    tier = {core: "핵심", ids[5]: "핵심", family: "계열", weak: "약함"}
    sp = ranking.spread(store, M80, defects)
    assert sp.tiers == {p: tier.get(p) for p in sound}
    assert (bad in sound, other in sound, ids[6] in sound) == (False, True, True)
    # 태그 없음 중 어느 아키타입에도 태그가 없는 것(빈 목록·태그 파일에 없는 캡처)
    assert sp.nowhere == frozenset(p for p in sound if p not in tier and p != other)
    signature = archetypes.get(store, M80).signature
    assert [(s.label, s.descriptor) for s in sp.strips] == [
        (t.label, t.descriptor) for t in signature
    ]
    sign = {"high": 1.0, "low": -1.0}  # 띠는 오른쪽이 잘 맞는 쪽이다
    for s, t in zip(sp.strips, signature, strict=True):
        want = {p: sign[t.prefer] * ranking.descriptors(vectors[p])[t.descriptor] for p in sound}
        assert s.values == pytest.approx(want)
        none = [want[p] for p in sound if p not in tier]
        assert s.core_lead == pytest.approx(_lead([want[core], want[ids[5]]], none))


@pytest.mark.parametrize("everyone", [False, True])
def test_spread_has_no_core_lead_without_core_or_untagged_captures(lib, everyone):
    store, ids = lib
    tagged, tier = (ids, "핵심") if everyone else (ids[:3], "계열")
    _write(store, {p: (p[:4], [_tag(tier)]) for p in tagged})
    sp = ranking.spread(store, M80, _defects(store))
    assert [s.core_lead for s in sp.strips] == [None] * len(archetypes.get(store, M80).signature)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (_signature(("no_such", "high")), "없는 Metric: 'no_such'"),
        ([{"label": "x", "descriptor": "air", "prefer": "up"}], "prefer"),
        ([{"label": "", "descriptor": "air", "prefer": "high"}], "label"),
        ([{"label": "x", "descriptor": "air", "prefer": "high", "weight": 2}], "weight"),
        (_signature(("air", "high")) * 2, "같은 이름의 아키타입 특징 항목"),
        ({"label": "x"}, "list"),
    ],
)
def test_set_signature_rejects_a_malformed_signature_and_writes_nothing(lib, data, message):
    store, _ = lib
    with pytest.raises((ValueError, ValidationError), match=message):
        ranking.set_signature(store, M80, data)
    assert store.read_state("archetypes") is None


def test_rank_rejects_a_stored_signature_naming_an_unknown_descriptor(lib):
    store, ids = lib
    bad = [{"label": "x", "descriptor": "gone", "prefer": "high"}]
    store.write_state("archetypes", [{"name": M80, "description": "d", "signature": bad}])
    _write(store, {ids[0]: ("a", [_tag("계열")])})
    for f in (ranking.rank, ranking.spread):
        with pytest.raises(ValueError, match=f"{M80} 아키타입 특징의 없는 Metric: 'gone'"):
            f(store, M80, _defects(store))


def test_set_signature_rejects_an_unknown_archetype(lib):
    store, _ = lib
    with pytest.raises(ValueError, match="없는 아키타입"):
        ranking.set_signature(store, "No_Such", [])


def test_ridges_split_sound_captures_by_archetype_and_chosen_tiers(lib):
    store, ids = lib
    vectors = {p: _m80_sound(float(i), 0.0) for i, p in enumerate(ids)}
    for pid, v in vectors.items():
        set_features(store, pid, v)
    bad, core, family, weak, blues = ids[:5]
    set_qtech_raw(store, bad, tail_dropout_ratio=qtech.FAIL_LINE["tail_dropout_ratio"])
    blues_name = "Blues_EoB_Vocal"
    _write(
        store,
        {
            bad: ("b", [_tag("핵심")]),  # 결함 캡처는 어느 줄에도 없다
            core: ("c", [_tag("핵심"), _tag("계열", archetype=blues_name)]),
            family: ("f", [_tag("계열")]),
            weak: ("w", [_tag("약함")]),
            blues: ("bl", [_tag("핵심", archetype=blues_name)]),
            STRAY: ("gone", [_tag("핵심")]),  # 라이브러리 밖 — 건너뛴다
        },
    )
    defects = _defects(store)
    sound = [p for p, d in defects.items() if not d]
    value = {p: ranking.descriptors(vectors[p])["upmid"] for p in sound}
    names = [a.name for a in archetypes.load(store)]
    tagged = {core, family, weak, blues}
    for tiers, rows in [
        (("핵심",), {M80: [core], blues_name: [blues]}),
        (("핵심", "계열"), {M80: [core, family], blues_name: [core, blues]}),
        (ranking.TIERS, {M80: [core, family, weak], blues_name: [core, blues]}),
    ]:
        r = ranking.ridges(store, defects, "upmid", tiers)
        assert sorted(r.everyone) == sorted(value.values())
        assert list(r.rows) == names  # 아키타입 순서 그대로, 빈 줄도 있다
        assert {n: sorted(v) for n, v in r.rows.items()} == {
            n: sorted(value[p] for p in rows.get(n, [])) for n in names
        }
        # 태그가 하나도 없는 캡처(고른 등급과 상관없이)
        assert sorted(r.untagged) == sorted(value[p] for p in sound if p not in tagged)


@pytest.mark.parametrize(
    ("descriptor", "tiers", "message"),
    [
        ("no_such", ("핵심",), "없는 Metric: 'no_such'"),
        ("upmid", (), "등급"),
        ("upmid", ("최고",), "등급"),
    ],
)
def test_ridges_reject_an_unknown_descriptor_or_tier(lib, descriptor, tiers, message):
    store, _ = lib
    with pytest.raises(ValueError, match=message):
        ranking.ridges(store, _defects(store), descriptor, tiers)


def test_rank_without_tags_is_empty_and_counts_are_zero(lib):
    store, _ = lib
    out = ranking.rank(store, M80, _defects(store))
    assert (out.rows, out.stale) == ([], 0)
    names = [a.name for a in archetypes.load(store)]
    assert ranking.counts(store, _defects(store)) == dict.fromkeys(names, 0)


def test_rank_rejects_an_unknown_archetype_and_a_tag_naming_one(lib):
    store, ids = lib
    with pytest.raises(ValueError, match="없는 아키타입: 'No_Such'"):
        ranking.rank(store, "No_Such", _defects(store))
    _write(store, {ids[0]: ("x", [_tag("계열", archetype="No_Such")])})
    for call in (ranking.rank, ranking.counts):
        args = (store, M80, _defects(store)) if call is ranking.rank else (store, _defects(store))
        with pytest.raises(ValueError, match=r"tags\.json의 아키타입이 없다: No_Such"):
            call(*args)


def test_a_tags_file_that_is_not_an_object_is_an_error_even_when_empty(lib):
    store, _ = lib
    store.write_state("tags", [])
    with pytest.raises(ValueError, match=r"tags\.json은 프로파일 → 태그의 객체"):
        ranking.load_tags(store)


# ---- 태그 가져오기 ----


def test_import_tags_validates_and_replaces_the_state(lib):
    store, ids = lib
    data = {
        ids[0]: {"label": "one", "tags": [_tag("핵심"), _tag("약함", archetype="Blues_EoB_Vocal")]}
    }
    assert ranking.import_tags(store, data, _defects(store)) == len(data)
    assert store.read_state("tags") == data
    newer = {ids[1]: {"label": "two", "tags": []}}
    assert ranking.import_tags(store, newer, _defects(store)) == len(newer)
    assert store.read_state("tags") == newer  # 합치지 않고 바꾼다


def test_import_tags_merge_replaces_only_the_given_captures(lib):
    store, ids = lib
    one = {ids[0]: {"label": "one", "tags": [_tag("핵심")]}}
    two = {ids[1]: {"label": "two", "tags": []}}
    stale = {STRAY: {"label": "gone", "tags": [_tag("약함")]}}  # 라이브러리에서 빠진 캡처
    store.write_state("tags", {**stale, **one})
    assert ranking.import_tags(store, two, _defects(store), merge=True) == len(two)
    assert store.read_state("tags") == {**stale, **one, **two}
    again = {ids[0]: {"label": "one again", "tags": [_tag("계열")]}}
    ranking.import_tags(store, again, _defects(store), merge=True)
    assert store.read_state("tags") == {**stale, **again, **two}
    with pytest.raises(ValueError, match="라이브러리에 없는 프로파일"):
        ranking.import_tags(store, {"e" * 64: {"label": "x", "tags": []}}, _defects(store), True)
    assert store.read_state("tags") == {**stale, **again, **two}


def test_import_tags_merge_over_a_broken_file_says_to_import_without_merge(lib):
    store, ids = lib
    store.write_state("tags", {ids[0]: {"label": "", "tags": []}})
    with pytest.raises(ValueError, match="--merge 없이 전체를 다시 넣어야 한다"):
        ranking.import_tags(store, {ids[1]: {"label": "x", "tags": []}}, _defects(store), True)
    assert store.read_state("tags") == {ids[0]: {"label": "", "tags": []}}


# ---- 판정 재료 ----


def _profiles(store):
    return {p.profile_id: p for p in pipeline.list_profiles(store)}


def test_captures_lists_what_the_agent_judges_tiers_from(lib):
    store, ids = lib
    profiles = _profiles(store)
    named, tagged = ids[0], ids[1]
    p = profiles[named]
    sibling = next(q for q in ids if q != named and profiles[q].path.parent == p.path.parent)
    bare = next(q for q in ids if profiles[q].path.parent != p.path.parent and q != tagged)
    (p.path.parent / "tone.json").write_text('{"id": 7, "title": "Tone A", "gear": "amp"}')
    (p.path.parent / "models.json").write_text(json.dumps({p.path.stem: "Model A"}))
    _write(store, {tagged: ("Tagged", [_tag("계열")])})
    set_qtech_raw(store, bare, ring_peak_db=qtech.FAIL_LINE["ring_peak_db"])
    defects = _defects(store)
    assert defects[bare]  # 결함 캡처도 판정 재료에 나온다
    got = {c["profile_id"]: c for c in ranking.captures(store, defects)}
    assert sorted(got) == sorted(defects)  # Gate 0 통과 캡처 전부(결함 캡처도 태그는 단다)
    assert {k: got[named][k] for k in ("tone", "model", "label", "tags")} == {
        "tone": "Tone A",
        "model": "Model A",
        "label": None,
        "tags": [],
    }
    assert (got[tagged]["label"], got[tagged]["tags"]) == ("Tagged", [_tag("계열")])
    assert (got[sibling]["tone"], got[sibling]["model"]) == ("Tone A", None)  # models.json에 없음
    assert (got[bare]["tone"], got[bare]["model"]) == (None, None)  # 이름 파일이 없는 폴더
    feats = pipeline.rank_measurement(store, bare)["features"]["high_dim"]
    assert got[bare]["sound"] == {k: round(v, 2) for k, v in ranking.descriptors(feats).items()}
    assert got[bare]["defects"] == list(defects[bare])
    assert (
        got[bare]["file"]
        == _profiles(store)[bare].path.relative_to(pipeline.library_dir(store)).as_posix()
    )
    untagged = ranking.captures(store, defects, untagged=True)
    assert sorted(c["profile_id"] for c in untagged) == sorted(set(defects) - {tagged})


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("models.json", '["not", "an", "object"]'),
        ("models.json", "{broken"),
        ("tone.json", '{"id": 7}'),  # 제목 없음
        ("tone.json", '{"title": null}'),
    ],
)
def test_captures_rejects_a_malformed_names_file_and_names_it(lib, name, content):
    store, ids = lib
    p = _profiles(store)[ids[0]]
    (p.path.parent / name).write_text(content)
    with pytest.raises(ValueError, match=f"이름 파일이 틀렸다: .*/{p.path.parent.name}/{name}"):
        ranking.captures(store, _defects(store))
    with pytest.raises(ValueError, match=f"이름 파일이 틀렸다: .*/{p.path.parent.name}/{name}"):
        ranking.display_names(store, [p])


def test_display_names_show_tone_title_and_capture_name(lib):
    store, ids = lib
    profiles = _profiles(store)
    p = profiles[ids[0]]
    sibling = next(q for q in ids if q != p.profile_id and profiles[q].path.parent == p.path.parent)
    bare = next(q for q in ids if profiles[q].path.parent != p.path.parent)
    tagged = next(q for q in ids if q not in (p.profile_id, sibling, bare))
    (p.path.parent / "tone.json").write_text('{"id": 7, "title": " Tone   A "}')
    (p.path.parent / "models.json").write_text(json.dumps({p.path.stem: "Model A"}))
    _write(store, {tagged: ("Tagged · 앞단 TS808", [_tag("계열")])})
    named = replace(profiles[sibling], metadata={"name": " Meta  Name "})  # models.json에 없음
    unnamed = profiles[bare]  # 이름 파일도 metadata name도 없다
    shown = [p, named, unnamed, profiles[tagged]]
    assert ranking.display_names(store, shown) == {
        p.profile_id: "Tone A / Model A",  # 사이 띄어쓰기는 한 칸으로
        sibling: "Tone A / Meta Name",
        bare: unnamed.path.stem,  # 톤 제목이 없으면 캡처 이름만
        tagged: "Tagged · 앞단 TS808",  # 에이전트가 확인한 태그의 이름이 먼저
    }
    assert ranking.display_names(store, []) == {}


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"label": "x", "tags": [_tag("최고")]}, "tier"),  # 없는 등급
        ({"label": "", "tags": []}, "label"),  # 빈 이름
        ({"label": "x", "tags": [], "note": "y"}, "note"),  # 모르는 키
        ({"label": "x"}, "tags"),
        ({"label": "x", "tags": [{"archetype": M80, "tier": "핵심"}]}, "why"),
        # 한 캡처에 같은 아키타입을 두 번 달면 줄이 둘이 되고 점수 모집단이 부푼다
        ({"label": "x", "tags": [_tag("핵심"), _tag("약함")]}, "같은 아키타입"),
    ],
)
def test_import_tags_rejects_a_malformed_entry_and_writes_nothing(lib, entry, message):
    store, ids = lib
    with pytest.raises(ValidationError, match=message):
        ranking.import_tags(store, {ids[0]: entry}, _defects(store))
    assert store.read_state("tags") is None


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({STRAY: {"label": "x", "tags": []}}, "라이브러리에 없는 프로파일: \\['ffffffffffff'\\]"),
        ("first", "아키타입이 없다: No_Such"),
        ([], "객체"),
    ],
)
def test_import_tags_rejects_unknown_references_and_writes_nothing(lib, data, message):
    store, ids = lib
    if data == "first":
        data = {ids[0]: {"label": "x", "tags": [_tag("계열", archetype="No_Such")]}}
    with pytest.raises(ValueError, match=message):
        ranking.import_tags(store, data, _defects(store))
    assert store.read_state("tags") is None
