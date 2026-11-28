"""톤 거리(계획 3.6): z-score, 대역 가중 기준선, 블록별 Ledoit-Wolf 고차원 거리, ΔEQ 피팅."""

import numpy as np
import pytest
from sklearn.covariance import LedoitWolf

from nam_map import dsp, features, matching

RNG = np.random.default_rng(7)
N = 60
HIGH = RNG.normal(0, 3, (N, 96)) + RNG.normal(0, 10, 96)
BASE = RNG.normal(0, 2, (N, 72)) + RNG.normal(0, 5, 72)
W = np.linspace(0.1, 1.0, dsp.N_ERB)
LIN = features.BLOCKS["lin"]


@pytest.fixture(scope="module")
def space():
    return matching.Space.fit(HIGH, BASE, W)


def test_zscore_library_has_zero_mean_unit_std_and_constant_column_is_zero():
    high = HIGH.copy()
    high[:, 3] = 5.0
    sp = matching.Space.fit(high, BASE, W)
    z = sp.z_high(high)
    np.testing.assert_allclose(z.mean(axis=0), 0, atol=1e-12)
    np.testing.assert_allclose(z[:, 3], 0)
    np.testing.assert_allclose(np.delete(z, 3, axis=1).std(axis=0), 1, rtol=1e-12)


@pytest.mark.parametrize("const", [5.0, 0.1, 1 / 3])  # 0.1·1/3은 평균이 1 ulp 어긋나 std ≈ 1e-17
def test_constant_library_column_is_zero_for_any_query_value(const):
    """표준편차 0인 열은 정보가 없다 — 질의 값이 달라도 z = 0이고 거리에 영향이 없다."""
    c = LIN.start + 1  # ΔEQ 피팅 경로(선형 블록)도 지난다
    high, base = HIGH.copy(), BASE.copy()
    high[:, c] = const
    base[:, 2] = const
    sp = matching.Space.fit(high, base, W)
    q_high, q_base = high[0].copy(), base[0].copy()
    q_high[c], q_base[2] = 99.0, 99.0
    assert sp.z_high(q_high)[c] == 0
    assert sp.z_base(q_base)[2] == 0
    assert sp.baseline(q_base, base[1:3])[0] == pytest.approx(sp.baseline(base[0], base[1:3])[0])
    d, _, _ = sp.high(q_high, high[1:3])
    d0, _, _ = sp.high(high[0], high[1:3])
    assert d == pytest.approx(d0, rel=1e-6)


def test_baseline_distance_is_weighted_euclidean_on_zscores(space):
    x, goldens = BASE[0], BASE[1:3]
    d, br = space.baseline(x, goldens)
    zb = (BASE - BASE.mean(0)) / BASE.std(0)
    e = zb[0] - zb[1:3].mean(0)
    sw = np.concatenate([np.sqrt(W), np.sqrt(W), np.ones(8)])
    want = np.sqrt(np.sum((sw * e) ** 2))
    assert d == pytest.approx(want)
    assert br["erb"] ** 2 + br["harm"] ** 2 == pytest.approx(want**2)
    assert br["harm"] == pytest.approx(np.linalg.norm(e[64:]))


def test_high_dim_breakdown_matches_manual_ledoit_wolf(space):
    x, goldens = HIGH[0], HIGH[1:2]
    d, br, _ = space.high(x, goldens)
    z = (HIGH - HIGH.mean(0)) / HIGH.std(0)
    e = z[0] - z[1]
    nl = slice(0, 64)
    p_nl = LedoitWolf().fit(z[:, nl]).precision_
    sw = np.diag(np.sqrt(W))
    p_lin = sw @ LedoitWolf().fit(z[:, LIN]).precision_ @ sw
    d_nl2 = e[nl] @ p_nl @ e[nl]
    d_pre2 = e[LIN] @ p_lin @ e[LIN]
    assert br["d_nl"] == pytest.approx(np.sqrt(d_nl2))
    assert br["d_pre"] == pytest.approx(np.sqrt(d_pre2))
    assert br["d_post"] <= br["d_pre"] + 1e-9
    parts = [br[f"nl_{b}"] for b in ("harm", "dyn", "touch")]
    assert sum(parts) == pytest.approx(d_nl2)
    assert d == pytest.approx(np.sqrt(0.65 * d_nl2 + 0.25 * br["d_post"] ** 2 + 0.10 * d_pre2))


def test_single_golden_identical_candidate_has_zero_distance(space):
    d_b, _ = space.baseline(BASE[4], BASE[4:5])
    d_h, br, eq = space.high(HIGH[4], HIGH[4:5])
    assert (d_b, d_h, br["d_post"]) == (0.0, pytest.approx(0.0, abs=1e-9), pytest.approx(0.0))
    assert all(abs(b.gain_db) <= 1e-6 for b in eq)


@pytest.mark.parametrize("n_golden", [1, 2])
def test_distances_defined_for_small_golden_sets(space, n_golden):
    d_b, _ = space.baseline(BASE[10], BASE[:n_golden])
    d_h, br, eq = space.high(HIGH[10], HIGH[:n_golden])
    assert np.isfinite([d_b, d_h, *br.values()]).all()
    assert len(eq) == matching.EQ_BANDS


def test_high_bounds_bracket_exact_distance(space):
    goldens = HIGH[:2]
    lb, ub = space.high_bounds(HIGH[2:12], goldens)
    exact = np.array([space.high(x, goldens)[0] for x in HIGH[2:12]])
    assert lb.shape == ub.shape == (10,)
    assert np.all(lb <= exact + 1e-9) and np.all(exact <= ub + 1e-9)


def test_top_high_equals_brute_force(space):
    goldens = HIGH[:2]
    pool = HIGH[2:40]
    exact = np.array([space.high(x, goldens)[0] for x in pool])
    order, top = space.top_high(pool, goldens, 5)
    assert list(order[:5]) == list(np.argsort(exact, kind="stable")[:5])
    assert sorted(order) == list(range(len(pool)))
    assert [t[0] for t in top] == pytest.approx(np.sort(exact)[:5])


def test_empty_goldens_is_error(space):
    with pytest.raises(ValueError, match="골든"):
        space.high(HIGH[0], HIGH[:0])
    with pytest.raises(ValueError, match="골든"):
        space.baseline(BASE[0], BASE[:0])


def test_fit_rejects_tiny_or_mismatched_library():
    with pytest.raises(ValueError):
        matching.Space.fit(HIGH[:1], BASE[:1], W)
    with pytest.raises(ValueError):
        matching.Space.fit(HIGH[:5], BASE[:4], W)
    with pytest.raises(ValueError):
        matching.Space.fit(HIGH[:, :90], BASE, W)


def _golden_with_eq(cand: np.ndarray, bands) -> np.ndarray:
    g = cand.copy()
    g[LIN] += matching.eq_response_db(bands, matching.band_centers_hz())
    return g


def test_delta_eq_recovers_known_eq_within_bounds(space):
    bands = [(300.0, 1.0, 3.0), (1200.0, 2.0, -4.0), (3000.0, 0.8, 2.0), (7000.0, 1.5, -3.5)]
    golden = _golden_with_eq(HIGH[5], bands)
    _, br, eq = space.high(HIGH[5], golden[None])
    assert br["d_post"] < 1e-3 * br["d_pre"]
    got = matching.eq_response_db(
        [(b.freq_hz, b.q, b.gain_db) for b in eq], matching.band_centers_hz()
    )
    want = matching.eq_response_db(bands, matching.band_centers_hz())
    np.testing.assert_allclose(got, want, atol=0.05)


def test_delta_eq_gain_respects_4_5_db_limit(space):
    golden = _golden_with_eq(HIGH[6], [(1000.0, 0.7, 12.0)])
    _, br, eq = space.high(HIGH[6], golden[None])
    gains = [b.gain_db for b in eq]
    assert max(gains) == pytest.approx(matching.EQ_GAIN_DB, abs=1e-6)
    assert all(-matching.EQ_GAIN_DB <= g <= matching.EQ_GAIN_DB for g in gains)
    assert 0 < br["d_post"] < br["d_pre"]
    for b in eq:
        assert matching.EQ_FREQ_HZ[0] <= b.freq_hz <= matching.EQ_FREQ_HZ[1]
        assert matching.EQ_Q[0] <= b.q <= matching.EQ_Q[1]


def test_eq_response_single_band_peak_gain_at_center():
    f = np.array([1000.0])
    assert matching.eq_response_db([(1000.0, 1.0, 4.0)], f)[0] == pytest.approx(4.0)
    assert matching.eq_response_db([(1000.0, 1.0, 0.0)], f)[0] == pytest.approx(0.0)


def test_hidden_cluster_member_ranks_in_top5_for_both_methods():
    rng = np.random.default_rng(3)
    centers_h = rng.normal(0, 6, (8, 96))
    centers_b = rng.normal(0, 6, (8, 72))
    high = np.repeat(centers_h, 8, axis=0) + rng.normal(0, 1, (64, 96))
    base = np.repeat(centers_b, 8, axis=0) + rng.normal(0, 1, (64, 72))
    sp = matching.Space.fit(high, base, W)
    members = list(range(16, 24))
    hidden, rest = members[0], members[1:]
    pool = [i for i in range(64) if i not in rest]
    for method in ("baseline", "high_dim"):
        if method == "baseline":
            d = [sp.baseline(base[i], base[rest])[0] for i in pool]
        else:
            d = [sp.high(high[i], high[rest])[0] for i in pool]
        top5 = [pool[j] for j in np.argsort(d)[:5]]
        assert hidden in top5, method
