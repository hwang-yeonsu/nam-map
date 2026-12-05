import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from nam_map import measure, qtech
from nam_map import stimuli as st
from nam_map import store as store_mod
from nam_map.store import ENGINE_VERSION, REFERENCE_IRS, STATE_NAMES, Store, write_json_atomic

PID = hashlib.sha256(b"profile").hexdigest()


def _arrays():
    return {
        "s1_out": np.linspace(-1, 1, 7, dtype=np.float32),
        "slope": np.float64(-3.25),
    }


def test_default_layout_under_local():
    s = Store()
    assert (s.results_dir, s.state_dir, s.calibration_dir) == (
        store_mod.Path("local/results"),
        store_mod.Path("local/state"),
        store_mod.Path("local/calibration"),
    )


def test_state_root_override(tmp_path):
    s = Store(root=tmp_path, state_dir=tmp_path / "smoke-state")
    s.write_state("labels", {PID: "amp"})
    assert json.loads((tmp_path / "smoke-state" / "labels.json").read_text()) == {PID: "amp"}
    assert s.results_dir == tmp_path / "results"


def test_save_load_result_round_trip(tmp_path):
    s = Store(root=tmp_path)
    assert s.has_result(PID) is False
    arrays = _arrays()
    s.save_result(PID, {"receptive_field": 6347}, arrays)
    assert s.has_result(PID) is True
    scalars, loaded = s.load_result(PID)
    assert scalars == {"receptive_field": 6347}
    assert sorted(loaded) == sorted(arrays)
    for k, v in arrays.items():
        assert loaded[k].dtype == np.asarray(v).dtype
        np.testing.assert_array_equal(loaded[k], v)
    assert sorted(p.name for p in s.results_dir.iterdir()) == [f"{PID}.json", f"{PID}.npz"]
    meta = json.loads((s.results_dir / f"{PID}.json").read_text())
    # 필드를 더하기만 한다: 옛 코드(engine_version·scalars만 읽는다)도 새 결과를 읽는다
    assert meta == {
        "engine_version": ENGINE_VERSION,
        "stimuli_sha256": store_mod.stimuli_sha256(),
        REFERENCE_IRS: None,  # config에 기준 IR 지문이 없는 저장소(결함 결과 등)
        "scalars": {"receptive_field": 6347},
    }


def test_empty_arrays_round_trip(tmp_path):
    s = Store(root=tmp_path)
    s.save_result(PID, {}, {})
    assert s.load_result(PID) == ({}, {})


def test_engine_version_mismatch_is_not_a_hit(tmp_path, monkeypatch):
    s = Store(root=tmp_path)
    s.save_result(PID, {}, _arrays())
    monkeypatch.setattr(store_mod, "ENGINE_VERSION", ENGINE_VERSION + "-next")
    assert s.has_result(PID) is False
    with pytest.raises(ValueError, match="엔진 버전"):
        s.load_result(PID)


def test_result_made_from_other_stimuli_is_not_a_hit(tmp_path, monkeypatch):
    s = Store(root=tmp_path)
    s.save_result(PID, {"x": 1}, {})
    monkeypatch.setattr(store_mod, "stimuli_sha256", lambda: "0" * 64)
    assert s.has_result(PID) is False
    with pytest.raises(ValueError, match=r"\(자극\)"):
        s.load_scalars(PID)


@pytest.fixture
def fresh_stimuli_fingerprint():
    """지문은 프로세스당 한 번 계산해 둔다 — 자극을 바꿔 보는 테스트 앞뒤로 비운다."""
    store_mod.stimuli_sha256.cache_clear()
    yield
    store_mod.stimuli_sha256.cache_clear()


def test_stimuli_fingerprint_follows_the_signals_and_the_analysis_windows(
    monkeypatch, fresh_stimuli_fingerprint
):
    stims = st.build_stimuli()
    s1 = next(k for k in stims if k.startswith("s1_"))
    s2, s3 = stims["s2"], stims["s3"]
    changed = {
        "signal": {**stims, "s2": replace(s2, signal=s2.signal * np.float32(0.5))},
        "window": {**stims, "s2": replace(s2, segments={**s2.segments, "burst": (0, 1)})},
        "notes": {**stims, "s3": replace(s3, notes=s3.notes[:-1])},
        "f0": {**stims, s1: replace(stims[s1], f0_hz=stims[s1].f0_hz + 1)},
    }
    got = {"base": store_mod.stimuli_sha256()}
    for name, stimuli in changed.items():
        monkeypatch.setattr(store_mod.st, "build_stimuli", lambda s=stimuli: s)
        store_mod.stimuli_sha256.cache_clear()
        got[name] = store_mod.stimuli_sha256()
    assert len(set(got.values())) == len(got)


def test_reference_ir_fingerprint_follows_how_the_samples_split_into_irs():
    # 바이트가 같아도 IR 경계·모양·형식이 다르면 다른 측정 입력이다
    x = np.linspace(-1, 1, 8, dtype=np.float32)
    variants = {
        "one": [x],
        "split": [x[:4], x[4:]],
        "2d": [x.reshape(2, 4)],
        "int": [x.view(np.int32)],
    }
    assert len({store_mod.irs_sha256(v) for v in variants.values()}) == len(variants)


@pytest.mark.parametrize(
    ("saved", "now"),
    [("a" * 64, "b" * 64), (None, "a" * 64), ("a" * 64, None)],
    ids=["other-irs", "irs-recorded-later", "irs-record-gone"],
)
def test_result_made_with_other_reference_irs_is_not_a_hit(tmp_path, saved, now):
    s = Store(root=tmp_path)
    s.write_state("config", {} if saved is None else {REFERENCE_IRS: saved})
    s.save_result(PID, {"x": 1}, {})
    assert s.has_result(PID) is True
    s.write_state("config", {} if now is None else {REFERENCE_IRS: now})
    assert s.has_result(PID) is False
    with pytest.raises(ValueError, match=r"\(기준 IR\)"):
        s.load_scalars(PID)


def test_result_from_before_the_input_fields_is_not_measured(tmp_path):
    # 이 필드가 생기기 전 결과는 무엇으로 쟀는지 모른다 — 기준 IR 기록이 없는 저장소에서도 막는다
    s = Store(root=tmp_path)
    write_json_atomic(
        s.results_dir / f"{PID}.json", {"engine_version": ENGINE_VERSION, "scalars": {"x": 1}}
    )
    assert s.has_result(PID) is False
    with pytest.raises(ValueError, match=r"\(자극, 기준 IR\)"):
        s.load_scalars(PID)


# 측정 코드(자극·dsp·gate0·qtech·features·결함 변형)가 ENGINE_VERSION을 올리지 않은 채 바뀌면
# 옛 결과가 캐시로 남는다. torch 없는 러너와 코드로 만든 IR의 측정값 중 바닥값(−140·−120·0)이
# 아닌 것을 묶는다. 값을 바꿀 때는 ENGINE_VERSION도 올린다
PINNED_MEASUREMENT = {
    "loudness_gain_db": -21.341939092934396,
    "slope_db_per_oct": -0.026437197734685995,
    "cep_peak_db": 9.656300010024195,
    "asr_db": -72.4845964417921,
    "ring_peak_db": 1.917495246924105,
    "silence_rms_dbfs": -101.23425041837656,
    "dc_db": -139.35177403479702,
    "high_dim_sum": -2785.1400346738646,
    "baseline_sum": -1197.0518398536979,
    # 원본에서는 꼬리 끊김이 0이라 변형으로 묶는다. mono_violation_rate는 이 러너로 0이라 못 묶는다
    "alias_asr_db_sum": -100.06345728452932,
    "ring_ring_peak_db_sum": 13.196777506578876,
    "gate_tail_dropout_ratio_sum": 1.4705553945977183,
    "tail_cut_18_24_db_sum": 8.127405889994636e-06,
}


def test_measurement_output_stays_pinned_while_the_engine_version_stays():
    def run(x):  # 비대칭 tanh + 고정 시드 잡음 바닥: 무음·DC·짝수 배음 지표도 바닥에 붙지 않는다
        y = np.tanh(4 * x.astype(np.float64) + 0.2) - np.tanh(0.2)
        return (y + 1e-4 * np.random.default_rng(0).standard_normal(len(x))).astype(np.float32)

    outputs = measure.run_stimuli(run)
    m = measure.measure_outputs(outputs, [np.exp(-np.arange(480) / 48.0)])
    q = m["qtech"]
    variants = measure.measure_variants(outputs, m["loudness_gain_db"])

    def variant_sum(kind, metric):  # 같은 종류 변형(약·중·강)의 그 지표 합
        return sum(r["qtech"][metric] for n, r in variants.items() if n.startswith(f"{kind}_"))

    # 게이트 변형은 꼬리를 완전히 닫아 끊김 깊이 문턱(DROP_DB)을 못 묶는다 — 양쪽 깊이로 깎는다
    notes = st.build_stimuli()["s3"].notes
    blk, start = st.FS // 100, notes[-1].start + 4 * st.FS  # 감쇠 음의 깊은 꼬리

    def cut_tail(db):
        g = outputs["s3"].astype(np.float64)
        for k in range(0, 40, 4):
            g[start + k * blk : start + (k + 2) * blk] *= 10 ** (-db / 20)
        return qtech.tail_dropout_ratio(g, notes)

    got = {
        "loudness_gain_db": m["loudness_gain_db"],
        **m["gate0"],
        **{k: q[k] for k in ("asr_db", "ring_peak_db", "silence_rms_dbfs", "dc_db")},
        "high_dim_sum": sum(m["features"]["high_dim"]),
        "baseline_sum": sum(m["features"]["baseline"]),
        **{
            f"{kind}_{metric}_sum": variant_sum(kind, metric)
            for kind, metric in (
                ("alias", "asr_db"),
                ("ring", "ring_peak_db"),
                ("gate", "tail_dropout_ratio"),
            )
        },
        "tail_cut_18_24_db_sum": cut_tail(18.0) + cut_tail(24.0),
    }
    assert got == pytest.approx(PINNED_MEASUREMENT, rel=1e-6, abs=1e-9), (
        "측정 출력이 바뀌었다 — ENGINE_VERSION을 올리고 값을 갱신"
    )


def test_missing_result_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        Store(root=tmp_path).load_result(PID)


@pytest.mark.parametrize("bad", ["../etc", "", PID.upper(), PID[:-1]])
def test_bad_profile_id_raises(tmp_path, bad):
    s = Store(root=tmp_path)
    with pytest.raises(ValueError, match="profile_id"):
        s.save_result(bad, {}, {})
    with pytest.raises(ValueError, match="profile_id"):
        s.has_result(bad)


def test_state_names_and_round_trip(tmp_path):
    assert STATE_NAMES == {
        "config",
        "archetypes",
        "labels",
        "approvals",
        "listening",
        "consumed",
        "tags",
    }
    s = Store(root=tmp_path)
    assert s.read_state("consumed") is None
    s.write_state("consumed", [{"set": "a"}])
    s.write_state("consumed", [{"set": "b"}])
    assert s.read_state("consumed") == [{"set": "b"}]
    assert [p.name for p in s.state_dir.iterdir()] == ["consumed.json"]


def test_unknown_state_name_raises(tmp_path):
    with pytest.raises(ValueError, match="state"):
        Store(root=tmp_path).write_state("label", {})


def test_calibration_round_trip_and_name_validation(tmp_path):
    s = Store(root=tmp_path)
    assert s.read_calibration("gate0") is None
    s.write_calibration("gate0", {"theta_slope": -18.0})
    assert s.read_calibration("gate0") == {"theta_slope": -18.0}
    assert [p.name for p in s.calibration_dir.iterdir()] == ["gate0.json"]
    with pytest.raises(ValueError, match="calibration"):
        s.write_calibration("../gate0", {})


def test_load_scalars_does_not_read_the_arrays(tmp_path):
    s = Store(root=tmp_path)
    s.save_result(PID, {"x": 1}, _arrays())
    (s.results_dir / f"{PID}.npz").unlink()
    assert s.load_scalars(PID) == {"x": 1}


def test_load_scalars_rejects_other_engine_version(tmp_path, monkeypatch):
    s = Store(root=tmp_path)
    s.save_result(PID, {"x": 1}, {})
    monkeypatch.setattr(store_mod, "ENGINE_VERSION", "other")
    with pytest.raises(ValueError, match="엔진 버전"):
        s.load_scalars(PID)


def test_atomic_write_puts_the_whole_file_on_disk_before_replacing(tmp_path, monkeypatch):
    """정전 뒤에 바뀐 이름이 빈 파일을 가리키지 않게 한다: 비운 뒤 fsync, 그다음 교체."""
    events = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd):
        events.append(("fsync", os.fstat(fd).st_size))  # 버퍼를 비우지 않았으면 0이다
        real_fsync(fd)

    def replace(src, dst):
        events.append(("replace", Path(dst).name))
        real_replace(src, dst)

    monkeypatch.setattr(store_mod.os, "fsync", fsync)
    monkeypatch.setattr(store_mod.os, "replace", replace)
    data = b"x" * 100
    store_mod.write_bytes_atomic(tmp_path / "f.bin", data)
    assert events == [("fsync", len(data)), ("replace", "f.bin")]
    assert (tmp_path / "f.bin").read_bytes() == data


def test_failed_json_write_keeps_previous_file(tmp_path):
    s = Store(root=tmp_path)
    s.write_state("config", {"a": 1})
    with pytest.raises(TypeError):
        s.write_state("config", {"a": object()})
    assert s.read_state("config") == {"a": 1}
    assert [p.name for p in s.state_dir.iterdir()] == ["config.json"]
