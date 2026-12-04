import gc
import hashlib
import json
import os
import uuid
import weakref
from collections import Counter
from functools import partial
from pathlib import Path

import numpy as np
import pytest
import torch
from fixtures import a2_dict, wavenet_submodel, write_nam

from nam_map import runner
from nam_map.models import Admission, AdmissionStatus
from nam_map.nam_file import NamFile
from nam_map.runner import evaluate_batch, load_submodel, run, run_stimuli
from nam_map.store import Store

AMP_META = {"gear_type": "amp", "gear_make": "Acme", "gear_model": "Test 100"}
N = 4800


def _noise(seed: int, n: int = N) -> np.ndarray:
    return (0.1 * np.random.default_rng(seed).standard_normal(n)).astype(np.float32)


# --- 단일 모델 추론 ---


def test_load_submodel_is_eval_mode():
    assert load_submodel(wavenet_submodel()).training is False


def test_run_returns_float32_same_length_matching_direct_call():
    sub = wavenet_submodel()
    x = _noise(0)
    y = run(load_submodel(sub), x)
    assert (y.dtype, y.shape) == (np.float32, x.shape)
    assert np.isfinite(y).all()
    model = load_submodel(sub)
    with torch.no_grad():
        expected = model(torch.from_numpy(x)[None])[0].numpy()
    np.testing.assert_array_equal(y, expected)


@pytest.mark.parametrize(
    "x",
    [np.zeros(10, dtype=np.float64), np.zeros((1, 10), dtype=np.float32), np.zeros(0, np.float32)],
    ids=["float64", "2d", "empty"],
)
def test_run_rejects_bad_input(x):
    with pytest.raises(ValueError, match="1-D float32"):
        run(load_submodel(wavenet_submodel()), x)


def test_run_stimuli_runs_each_separately():
    model = load_submodel(wavenet_submodel())
    stimuli = {"a": _noise(1, 3000), "b": _noise(2, 5000)}
    out = run_stimuli(model, stimuli)
    assert list(out) == ["a", "b"]
    for k, x in stimuli.items():
        np.testing.assert_array_equal(out[k], run(model, x))
    assert run_stimuli(model, {}) == {}


# --- 배치 ---


def _measure(marker_dir: Path, nf: NamFile):
    """워커에서 실행된다. 호출마다 마커 파일을 남겨 프로세스 간 호출 수를 센다."""
    (marker_dir / f"{nf.profile_id}-{uuid.uuid4().hex}").touch()
    arrays = {f"out_{mv}": run(load_submodel(m), _noise(0)) for mv, m in nf.submodels}
    return {"n_submodels": len(nf.submodels)}, arrays


def _library(root: Path) -> dict[str, Path]:
    bad_weights = a2_dict(metadata=AMP_META, seed=7)
    bad_weights["config"]["submodels"][1]["model"]["weights"] = [0.0]  # 추론 단계에서 실패
    specs = {
        "amp": a2_dict(metadata=AMP_META),
        "amp_cab": a2_dict(metadata={**AMP_META, "gear_type": "amp_cab"}, seed=2),
        "a1": wavenet_submodel(),
        "sr44k": a2_dict(metadata=AMP_META, sample_rate=44100),
        "pedal": a2_dict(metadata={**AMP_META, "gear_type": "pedal"}),
        "studio": a2_dict(metadata={**AMP_META, "gear_type": "studio"}),
        "no_gear_type": a2_dict(metadata={"gear_make": "Acme", "gear_model": "X"}),
        "broken_json": '{"architecture": "Slimm',
        "empty": "",
        "empty_submodels": {**a2_dict(metadata=AMP_META), "config": {"submodels": []}},
        "bad_weights": bad_weights,
    }
    return {
        k: write_nam(root, v, tone_id=f"t{i}", name=f"{k}.nam")
        for i, (k, v) in enumerate(specs.items())
    }


def _by_name(records):
    return {r.file.path.stem: r for r in records}


def test_evaluate_batch_judges_every_file_and_skips_cached(tmp_path):
    lib_root, markers = tmp_path / "lib", tmp_path / "markers"
    markers.mkdir()
    paths = _library(lib_root)
    store = Store(root=tmp_path / "local")
    measure = partial(_measure, markers)

    records = _by_name(evaluate_batch(sorted(paths.values()), lib_root, store, measure, workers=2))

    assert sorted(records) == sorted(paths)
    expected = {
        "amp": Admission.included("amp"),
        "amp_cab": Admission.included("amp_cab"),
        "a1": Admission.excluded("A2 아님: WaveNet"),
        "sr44k": Admission.excluded("sample_rate=44100"),
        "pedal": Admission.excluded("gear_type=pedal"),
        "studio": Admission.excluded("gear_type=studio"),
        "no_gear_type": Admission.excluded("gear_type 없음 — 라벨 지정 필요"),
        "empty": Admission.failed("빈 파일"),
        "empty_submodels": Admission.failed("submodels 비어 있음"),
    }
    assert {k: records[k].admission for k in expected} == expected
    assert records["broken_json"].admission.reason.startswith("JSON 파싱 실패: ")
    assert records["bad_weights"].admission.status == "failed"
    assert records["bad_weights"].admission.reason.startswith("추론 실패: ")

    measured = ["amp", "amp_cab", "bad_weights"]  # 포함 판정을 받은 파일만 추론한다
    first_calls = sorted(p.name.split("-")[0] for p in markers.iterdir())
    assert first_calls == sorted(records[k].file.profile_id for k in measured)
    assert {k: r.cached for k, r in records.items() if r.admission.status == "included"} == {
        "amp": False,
        "amp_cab": False,
    }

    scalars, arrays = store.load_result(records["amp"].file.profile_id)
    assert scalars == {"n_submodels": 2}
    assert sorted(arrays) == ["out_0.5", "out_1.0"]
    assert all(a.shape == (N,) and np.isfinite(a).all() for a in arrays.values())
    assert store.has_result(records["bad_weights"].file.profile_id) is False

    # 재실행: 같은 hash는 건너뛰고, 실패는 캐시하지 않으므로 다시 시도한다
    again = _by_name(evaluate_batch(sorted(paths.values()), lib_root, store, measure, workers=2))
    second_calls = sorted(p.name.split("-")[0] for p in markers.iterdir())
    assert second_calls == sorted([*first_calls, records["bad_weights"].file.profile_id])
    assert (again["amp"].cached, again["amp_cab"].cached) == (True, True)
    assert {k: r.admission for k, r in again.items()} == {
        k: r.admission for k, r in records.items()
    }


def test_evaluate_batch_uses_labels(tmp_path):
    lib_root, markers = tmp_path / "lib", tmp_path / "markers"
    markers.mkdir()
    path = write_nam(lib_root, a2_dict(metadata={"gear_make": "A", "gear_model": "B"}))
    labels = {hashlib.sha256(path.read_bytes()).hexdigest(): "amp"}
    store = Store(root=tmp_path / "local")
    (rec,) = evaluate_batch([path], lib_root, store, partial(_measure, markers), labels=labels)
    assert rec.admission == Admission.included("amp")
    assert len(list(markers.iterdir())) == 1


def test_evaluate_batch_empty_input(tmp_path, capsys):
    store = Store(root=tmp_path)
    assert evaluate_batch([], tmp_path, store, partial(_measure, tmp_path)) == []


def test_evaluate_batch_prints_heartbeat(tmp_path, capsys):
    lib_root, markers = tmp_path / "lib", tmp_path / "markers"
    markers.mkdir()
    paths = [
        write_nam(lib_root, a2_dict(metadata=AMP_META, seed=s), name=f"m{s}.nam") for s in (0, 2)
    ]
    store = Store(root=tmp_path / "local")
    evaluate_batch(paths, lib_root, store, partial(_measure, markers), workers=2, heartbeat_s=0.0)
    lines = capsys.readouterr().out.splitlines()
    beats = [ln for ln in lines if ln.startswith("[heartbeat]")]
    assert len(beats) >= 1
    assert beats[-1].endswith(f"측정 {len(paths)}/{len(paths)}, 실패 0")


def _measure_or_die(marker_dir: Path, nf: NamFile):
    if nf.path.name == "die.nam":
        os._exit(1)  # OOM·세그폴트처럼 예외 없이 프로세스가 사라진다
    return _measure(marker_dir, nf)


def test_worker_death_fails_only_its_window_and_batch_finishes(tmp_path):
    lib_root, markers = tmp_path / "lib", tmp_path / "markers"
    markers.mkdir()
    paths = [
        write_nam(lib_root, a2_dict(metadata=AMP_META, seed=s), tone_id=f"t{s}", name=f"{n}.nam")
        for s, n in enumerate(["a", "die", "z"])
    ]
    store = Store(root=tmp_path / "local")
    recs = _by_name(
        evaluate_batch(paths, lib_root, store, partial(_measure_or_die, markers), workers=1)
    )
    assert recs["die"].admission.status is AdmissionStatus.FAILED
    assert recs["die"].admission.reason.startswith("워커 비정상 종료")
    assert [store.has_result(recs[n].file.profile_id) for n in ("a", "die", "z")] == [
        True,
        False,
        True,
    ]
    assert [recs[n].admission.status for n in ("a", "z")] == [AdmissionStatus.INCLUDED] * 2


def test_unreadable_path_is_failed_and_the_rest_are_measured(tmp_path):
    lib_root, markers = tmp_path / "lib", tmp_path / "markers"
    markers.mkdir()
    bad = lib_root / "t0" / "bad.nam"
    bad.mkdir(parents=True)  # rglob("*.nam")이 디렉터리도 돌려준다
    good = write_nam(lib_root, a2_dict(metadata=AMP_META), tone_id="t1", name="good.nam")
    store = Store(root=tmp_path / "local")
    recs = _by_name(
        evaluate_batch([bad, good], lib_root, store, partial(_measure, markers), workers=1)
    )
    assert recs["bad"].admission.status is AdmissionStatus.FAILED
    assert recs["bad"].admission.reason.startswith("읽기 실패: IsADirectoryError")
    assert store.has_result(recs["good"].file.profile_id) is True


def _amps(root: Path, names: list[str]) -> list[Path]:
    return [
        write_nam(root, a2_dict(metadata=AMP_META, seed=s), tone_id=f"t{s}", name=f"{n}.nam")
        for s, n in enumerate(names)
    ]


def test_weights_are_read_at_hand_off_not_held_for_the_whole_batch(tmp_path, monkeypatch):
    lib_root, markers = tmp_path / "lib", tmp_path / "markers"
    markers.mkdir()
    paths = _amps(lib_root, ["a", "b", "c"])
    real, held, reads = runner.read_nam, [], []

    def tracking(path, *a, **kw):
        gc.collect()
        reads.append((path.name, sum(r() is not None for r in held)))  # 살아 있는 가중치 묶음 수
        nf = real(path, *a, **kw)
        held.append(weakref.ref(nf))
        return nf

    monkeypatch.setattr(runner, "read_nam", tracking)
    store = Store(root=tmp_path / "local")
    evaluate_batch(paths, lib_root, store, partial(_measure, markers), workers=1)
    judged, handed = reads[: len(paths)], reads[len(paths) :]
    assert [n for n, _ in judged] == [p.name for p in paths]
    # 판정하는 동안 가중치를 든 것은 직전에 읽은 파일 하나뿐이다(모아 두면 0, 1, 2)
    assert [k for _, k in judged] == [0, 1, 1]
    assert [n for n, _ in handed] == [p.name for p in paths]  # 워커에 넘길 때 다시 읽는다


def test_a_file_changed_after_judging_is_not_measured_under_the_old_id(tmp_path, monkeypatch):
    lib_root, markers = tmp_path / "lib", tmp_path / "markers"
    markers.mkdir()
    paths = _amps(lib_root, ["a", "edited"])
    real, seen = runner.read_nam, Counter[str]()

    def edit_before_hand_off(path, *a, **kw):
        seen[path.name] += 1
        if (path.name, seen[path.name]) == ("edited.nam", 2):  # 판정 뒤, 워커에 넘기기 직전
            path.write_text(json.dumps(a2_dict(metadata=AMP_META, seed=9)))
        return real(path, *a, **kw)

    monkeypatch.setattr(runner, "read_nam", edit_before_hand_off)
    judged = hashlib.sha256(paths[1].read_bytes()).hexdigest()
    store = Store(root=tmp_path / "local")
    recs = _by_name(evaluate_batch(paths, lib_root, store, partial(_measure, markers), workers=1))
    assert (recs["edited"].file.profile_id, recs["edited"].admission) == (
        judged,
        Admission.failed(runner.FILE_CHANGED),
    )
    assert [p.name.split("-")[0] for p in markers.iterdir()] == [recs["a"].file.profile_id]


def test_a_save_failure_fails_only_that_file_and_the_batch_goes_on(tmp_path, capsys):
    lib_root, markers = tmp_path / "lib", tmp_path / "markers"
    markers.mkdir()
    paths = _amps(lib_root, ["a", "blocked", "z"])
    store = Store(root=tmp_path / "local")
    blocked = hashlib.sha256(paths[1].read_bytes()).hexdigest()
    (store.results_dir / f"{blocked}.npz").mkdir(parents=True)  # 결과 자리를 막는다
    recs = _by_name(
        evaluate_batch(
            paths, lib_root, store, partial(_measure, markers), workers=1, heartbeat_s=0.0
        )
    )
    assert recs["blocked"].admission.status is AdmissionStatus.FAILED
    assert recs["blocked"].admission.reason.startswith("저장 실패: IsADirectoryError")
    assert [store.has_result(recs[n].file.profile_id) for n in ("a", "blocked", "z")] == [
        True,
        False,
        True,
    ]
    beats = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("[heartbeat]")]
    assert beats[-1].endswith(f"측정 {len(paths)}/{len(paths)}, 실패 1")


def test_evaluate_batch_rejects_zero_workers(tmp_path):
    with pytest.raises(ValueError, match="workers"):
        evaluate_batch([], tmp_path, Store(root=tmp_path), partial(_measure, tmp_path), workers=0)
