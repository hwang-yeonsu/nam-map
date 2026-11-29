import hashlib
import threading

import pytest

from nam_map.listening import (
    N_TRIALS,
    append_listening,
    grade_blind,
    make_blind_trials,
    recommendation_verdict,
)
from nam_map.models import VerificationStatus
from nam_map.store import Store

IR = "a" * 64
DI = "b" * 64


def h(x: object) -> str:
    return hashlib.sha256(str(x).encode()).hexdigest()


def _rankings() -> dict[tuple[str, str], list[str]]:
    """아키타입 A(골든 2개), B(골든 1개). 랭킹 앞에 골든을 섞어 둔다."""
    ga1, ga2, gb = h("ga1"), h("ga2"), h("gb")
    cands_a = [h(f"a{i}") for i in range(12)]
    cands_b = [h(f"b{i}") for i in range(9)]
    return {
        ("A", ga1): [ga1, ga2, *cands_a],
        ("A", ga2): [ga2, cands_a[3], ga1, *cands_a[:3], *cands_a[4:]],
        ("B", gb): [*cands_b[:2], gb, *cands_b[2:]],
    }


def _make(seed: int = 0, rankings=None, gains=None):
    return make_blind_trials(
        "high_dim",
        _rankings() if rankings is None else rankings,
        seed=seed,
        ir_sha256=IR,
        di_clips={"clip": DI},
        gains=gains,
    )


# --- 블라인드 시행 생성 ---


def test_trials_exclude_goldens_and_controls_come_from_outside_top5():
    rankings = _rankings()
    goldens = {a: {g for (a2, g) in rankings if a2 == a} for a, _ in rankings}
    ts = _make()
    assert len(ts.trials) == N_TRIALS
    for t in ts.trials:
        pool = [p for p in rankings[(t.archetype, t.golden)] if p not in goldens[t.archetype]]
        controls = [o for o in t.options if o != t.recommendation]
        assert t.recommendation == pool[0]
        assert len(t.options) == 3 and len(set(t.options)) == 3
        assert t.recommendation in t.options
        assert set(controls) <= set(pool[5:])
        assert t.control_ranks == [pool.index(c) + 1 for c in controls]
        assert min(t.control_ranks) >= 6


def test_trials_round_robin_over_sorted_pairs():
    pairs = sorted(_rankings())
    ts = _make()
    assert [(t.archetype, t.golden) for t in ts.trials] == [
        pairs[i % len(pairs)] for i in range(N_TRIALS)
    ]


def test_trials_seed_reproducible_and_recorded():
    a, b, c = _make(seed=3), _make(seed=3), _make(seed=4)
    assert a == b
    assert a != c
    assert (a.method, a.seed, a.ir_sha256, a.di_clips) == ("high_dim", 3, IR, {"clip": DI})


def test_trials_shuffle_option_order():
    positions = {t.options.index(t.recommendation) for t in _make().trials}
    assert len(positions) > 1


def test_trials_gain_diagnostics():
    rankings = _rankings()
    every = {p for r in rankings.values() for p in r}
    gains = {p: float(i) / 10 for i, p in enumerate(sorted(every))}
    for t in _make(gains=gains).trials:
        assert t.gain_diffs == [gains[o] - gains[t.golden] for o in t.options]


def test_trials_without_gains_record_none():
    assert {t.gain_diffs for t in _make().trials} == {None}


def test_trials_gain_missing_for_used_profile_errors():
    rankings = _rankings()
    gains = {p: 0.5 for r in rankings.values() for p in r}
    del gains[h("ga1")]
    with pytest.raises(ValueError, match="gain"):
        _make(gains=gains)


def test_trials_need_seven_candidates_after_golden_exclusion():
    g = h("g")
    seven = [h(i) for i in range(7)]
    assert len(_make(rankings={("A", g): [g, *seven]}).trials) == N_TRIALS
    with pytest.raises(ValueError, match="7"):
        _make(rankings={("A", g): [g, *seven[:6]]})


@pytest.mark.parametrize(
    "rankings",
    [
        {},
        {("A", h("g")): [h(i) for i in range(7)] + [h(0)]},  # 중복
        {("A", "not-a-hash"): [h(i) for i in range(7)]},
        {("A", h("g")): [h(i) for i in range(6)] + ["bad"]},
    ],
    ids=["empty", "duplicate", "bad-golden", "bad-candidate"],
)
def test_trials_malformed_input_errors(rankings):
    with pytest.raises(ValueError):
        _make(rankings=rankings)


@pytest.mark.parametrize("clips", [{}, {"clip": "not-a-hash"}], ids=["no-clip", "bad-sha"])
def test_trials_need_a_valid_di_clip_record(clips):
    with pytest.raises(ValueError):
        make_blind_trials("high_dim", _rankings(), seed=0, ir_sha256=IR, di_clips=clips)


# --- 채점 ---


def _answers(ts, n_correct: int) -> list[str]:
    return [
        t.recommendation if i < n_correct else next(o for o in t.options if o != t.recommendation)
        for i, t in enumerate(ts.trials)
    ]


@pytest.mark.parametrize(("n_correct", "passed"), [(6, False), (7, True), (10, True), (0, False)])
def test_grade_boundary(n_correct, passed):
    ts = _make()
    g = grade_blind(ts, _answers(ts, n_correct))
    assert (g.n_correct, g.passed) == (n_correct, passed)
    assert g.correct == [i < n_correct for i in range(N_TRIALS)]
    assert (g.method, g.seed, g.ir_sha256, g.di_clips) == ("high_dim", 0, IR, {"clip": DI})


@pytest.mark.parametrize("n", [0, 9, 11])
def test_grade_wrong_answer_count_errors(n):
    ts = _make()
    answers = (_answers(ts, 10) * 2)[:n]
    with pytest.raises(ValueError, match="10"):
        grade_blind(ts, answers)


def test_grade_answer_not_among_options_errors():
    ts = _make()
    answers = _answers(ts, 10)
    answers[4] = ts.trials[4].golden
    with pytest.raises(ValueError, match="보기"):
        grade_blind(ts, answers)


# --- 추천 합격 판정 ---


@pytest.mark.parametrize(
    ("auto_rate", "auto_trials", "blind", "status", "text"),
    [
        (0.7, 10, 7, VerificationStatus.PASSED, "통과"),
        (0.69, 10, 10, VerificationStatus.FAILED, "검증 미통과"),
        (0.9, 10, 6, VerificationStatus.FAILED, "검증 미통과"),
        (0.9, 9, 10, VerificationStatus.NEEDS_USER, "판정 불가"),
        (0.0, 0, None, VerificationStatus.NEEDS_USER, "골든 추가"),
        (0.9, 12, None, VerificationStatus.NEEDS_USER, "블라인드"),
    ],
)
def test_recommendation_verdict(auto_rate, auto_trials, blind, status, text):
    v = recommendation_verdict(auto_rate, auto_trials, blind, method="baseline")
    assert (v.name, v.status) == ("baseline", status)
    assert text in v.detail


@pytest.mark.parametrize(
    ("auto_rate", "auto_trials", "blind"),
    [(70.0, 10, 7), (-0.1, 10, 7), (0.8, -1, 7), (0.8, 10, 11), (0.8, 10, -1)],
)
def test_recommendation_verdict_out_of_range_errors(auto_rate, auto_trials, blind):
    with pytest.raises(ValueError):
        recommendation_verdict(auto_rate, auto_trials, blind, method="baseline")


# --- 기록 ---


def test_append_listening_keeps_ir_sha256_on_every_record(tmp_path):
    store = Store(root=tmp_path / "local")
    ts = _make()
    grade = grade_blind(ts, _answers(ts, 7))
    append_listening(store, "blind_trials", ts.model_dump(mode="json"))
    append_listening(store, "blind_grade", grade.model_dump(mode="json"))
    saved = store.read_state("listening")
    assert [r["kind"] for r in saved] == ["blind_trials", "blind_grade"]
    assert [r["ir_sha256"] for r in saved] == [IR, IR]
    assert saved[0] == {"kind": "blind_trials", **ts.model_dump(mode="json")}


def test_append_listening_loses_no_record_under_threads(tmp_path):
    store = Store(root=tmp_path / "local")
    n_threads, per = 8, 15

    def work(k: int) -> None:
        for j in range(per):
            append_listening(store, "play", {"ir_sha256": IR, "k": k, "j": j})

    threads = [threading.Thread(target=work, args=(k,)) for k in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    got = sorted((r["k"], r["j"]) for r in store.read_state("listening"))
    assert got == sorted((k, j) for k in range(n_threads) for j in range(per))


@pytest.mark.parametrize("record", [{"rho": 0.5}, {"ir_sha256": "xyz"}])
def test_append_listening_rejects_record_without_valid_ir_sha256(tmp_path, record):
    store = Store(root=tmp_path / "local")
    append_listening(store, "spearman", {"ir_sha256": IR, "rho": 0.1})
    with pytest.raises(ValueError, match="ir_sha256"):
        append_listening(store, "spearman", record)
    assert store.read_state("listening") == [{"kind": "spearman", "ir_sha256": IR, "rho": 0.1}]
