"""결함 주입(defects) 테스트 — 지표 없이 신호 성질만 본다."""

import numpy as np
import pytest

from nam_map import defects as df
from nam_map import stimuli as st

FS = st.FS
STIMS = st.build_stimuli()


def _amp(x: np.ndarray) -> np.ndarray:
    return np.tanh(3 * x.astype(np.float64))


OUTS = {k: _amp(v.signal) for k, v in STIMS.items()}


def test_constants_pinned():
    assert df.ALIAS_GAINS == (2.0, 4.0, 8.0)
    assert df.ALIAS_EPS == 1.0
    assert df.OVERSAMPLE == 4
    assert df.RING_FREQS_HZ == (9000.0, 10500.0, 12000.0)
    assert df.RING_T60_S == 0.1
    assert df.RING_LEVELS_DB == (-30.0, -24.0, -18.0)
    assert df.GATE_SWITCH_PROBS == (0.1, 0.3, 0.5)
    assert df.GATE_BLOCK == 480
    assert df.GATE_TAIL_DB == -30.0
    assert df.GATE_SEED == 20261128
    assert df.DEFECT_STIMULI == ("s1_443", "s1_1249", "s1_2633", "s2", "s3")


def test_variants_are_3_kinds_by_3_strengths():
    assert [(v.kind, v.strength, v.param) for v in df.VARIANTS] == [
        ("alias", 0, 2.0), ("alias", 1, 4.0), ("alias", 2, 8.0),
        ("ring", 0, -30.0), ("ring", 1, -24.0), ("ring", 2, -18.0),
        ("gate", 0, 0.1), ("gate", 1, 0.3), ("gate", 2, 0.5),
    ]  # fmt: skip
    assert [v.name for v in df.VARIANTS][:2] == ["alias_0", "alias_1"]


def _nonharmonic_energy(y: np.ndarray, f0: int) -> float:
    a, b = STIMS[f"s1_{f0}"].segments["analysis"]
    p = np.abs(np.fft.rfft(y[a:b])) ** 2
    harm = np.zeros(len(p), dtype=bool)
    harm[np.arange(f0, FS // 2, f0)] = True
    harm[0] = True
    return float(p[~harm].sum())


@pytest.mark.parametrize("g", [2.0, 4.0, 8.0])
def test_alias_raises_nonharmonic_energy(g):
    y = OUTS["s1_1249"]
    z = df.alias(y, g)
    assert _nonharmonic_energy(z, 1249) > 10 * _nonharmonic_energy(y, 1249)


def test_alias_stronger_gain_more_foldback():
    y = OUTS["s1_2633"]
    e = [_nonharmonic_energy(df.alias(y, g), 2633) for g in df.ALIAS_GAINS]
    assert e[0] < e[1] < e[2]


def test_alias_leaves_unclipped_region_exact():
    y = OUTS["s2"]
    z = df.alias(y, 8.0)
    a, b = STIMS["s2"].segments["silence"]
    np.testing.assert_array_equal(z[a : b - 200], y[a : b - 200])
    assert float(np.max(np.abs(z - y))) > 0.0


def test_ring_added_component_level_exact():
    y = OUTS["s2"]
    for lv in df.RING_LEVELS_DB:
        z = df.ring(y, lv)
        rel = np.sqrt(np.mean((z - y) ** 2) / np.mean(y**2))
        assert 20 * np.log10(rel) == pytest.approx(lv, abs=1e-9)


def test_ring_raises_8_to_12k_energy():
    y = OUTS["s2"]
    a, b = STIMS["s2"].segments["burst"]

    def band(v: np.ndarray, lo: float, hi: float) -> float:
        p = np.abs(np.fft.rfft(v[a:b])) ** 2
        f = np.fft.rfftfreq(b - a, 1 / FS)
        return float(p[(f >= lo) & (f <= hi)].sum())

    z = df.ring(y, -30.0)
    added = z - y
    assert band(z, 8000, 12500) > band(y, 8000, 12500)
    # 더해진 성분의 에너지는 거의 전부 8~12.5 kHz에 있다(나머지는 구간 경계의 과도 응답)
    assert band(added, 8000, 12500) / band(added, 0, FS / 2) > 0.95


def test_ring_on_silence_errors():
    with pytest.raises(ValueError, match="무음 출력"):
        df.ring(np.zeros(FS), -30.0)


def _tail_mask(y: np.ndarray) -> np.ndarray:
    """음마다 10 ms 블록 RMS가 그 음 피크 블록 −30 dB 아래(피크 뒤)인 샘플."""
    mask = np.zeros(len(y), dtype=bool)
    blk = df.GATE_BLOCK
    for n in STIMS["s3"].notes:
        nb = (n.end - n.start) // blk
        seg = y[n.start : n.start + nb * blk].reshape(nb, blk)
        db = 10 * np.log10(np.mean(seg**2, axis=1) + 1e-30)
        pk = int(np.argmax(db))
        for k in range(pk + 1, nb):
            if db[k] < db[pk] - 30:
                mask[n.start + k * blk : n.start + (k + 1) * blk] = True
    return mask


@pytest.mark.parametrize("p", [0.1, 0.3, 0.5])
def test_gate_only_alters_tail_samples(p):
    y = OUTS["s3"]
    z = df.gate(y, STIMS["s3"].notes, p)
    changed = z != y
    tail = _tail_mask(y)
    assert int(changed.sum()) > 0
    assert int((changed & ~tail).sum()) == 0
    np.testing.assert_array_equal(z[changed], 0.0)  # 이득 0/1


def test_gate_more_switching_with_higher_prob():
    y = OUTS["s3"]
    notes = STIMS["s3"].notes
    flips = []
    for p in df.GATE_SWITCH_PROBS:
        g = (df.gate(y, notes, p) != 0).astype(int)
        flips.append(int(np.abs(np.diff(g[_tail_mask(y)])).sum()))
    assert flips[0] < flips[1] < flips[2]


def test_gate_deterministic():
    y = OUTS["s3"]
    notes = STIMS["s3"].notes
    np.testing.assert_array_equal(df.gate(y, notes, 0.3), df.gate(y, notes, 0.3))


def test_apply_variant_targets_and_purity():
    snapshot = {k: v.copy() for k, v in OUTS.items()}
    for v in df.VARIANTS:
        out = df.apply_variant(OUTS, v)
        assert set(out) == set(OUTS)
        touched = {k for k in OUTS if not np.array_equal(out[k], OUTS[k])}
        expected = {"s3"} if v.kind == "gate" else set(df.DEFECT_STIMULI)
        assert touched == expected
    for k in OUTS:
        np.testing.assert_array_equal(OUTS[k], snapshot[k])  # 입력을 바꾸지 않는다


@pytest.mark.parametrize("bad", [np.array([]), np.array([0.1, np.nan])])
def test_defects_reject_bad_input(bad):
    with pytest.raises(ValueError, match="alias input: "):
        df.alias(bad, 2.0)
    with pytest.raises(ValueError, match="ring input: "):
        df.ring(bad, -30.0)
