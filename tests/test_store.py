import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest

from nam_map import store as store_mod
from nam_map.store import ENGINE_VERSION, STATE_NAMES, Store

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
    assert json.loads((s.results_dir / f"{PID}.json").read_text())["engine_version"] == (
        ENGINE_VERSION
    )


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
    """정전 뒤에 바뀐 이름이 빈 파일을 가리키지 않게 한다(이슈 #3): 비운 뒤 fsync, 그다음 교체."""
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
