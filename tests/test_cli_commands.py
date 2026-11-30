"""`nam-map` 나머지 하위 명령: 상태 명령, 추천 종료 코드 3, 리포트, 검증 배선."""

import json
import re

import numpy as np
import pytest
import soundfile as sf
from pipeline_fixtures import build_library, by_name

from nam_map import archetypes, cli, features, gate0, pipeline, recommend
from nam_map.store import Store


@pytest.fixture
def lib(tmp_path):
    store, entries = build_library(tmp_path)
    irs = gate0.synth_cab_responses(4)
    pipeline.calibrate_gate0(store, irs[:2], irs[2:])
    pipeline.calibrate_qtech(store)
    ir_dir = tmp_path / "irs"
    (ir_dir / pipeline.REFERENCE_TONE).mkdir(parents=True)
    for i, h in enumerate(irs[:2]):
        sf.write(ir_dir / pipeline.REFERENCE_TONE / f"{i}.wav", h.astype(np.float32), 48000)
    return store, entries, ["--root", str(store.root)], ir_dir


def _run(capsys, argv):
    code = cli.main(argv)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_recommend_without_golden_exits_3(lib, capsys):
    _, _, root, ir_dir = lib
    code, _, err = _run(capsys, [*root, "recommend", "Clean_Glassy_Funk", "--ir-dir", str(ir_dir)])
    assert code == cli.EXIT_GOLDEN_REQUIRED == 3
    assert "골든 캡처 지정 필요: Clean_Glassy_Funk" in err


def test_archetype_commands_and_recommend(lib, capsys, tmp_path):
    store, entries, root, ir_dir = lib
    code, out, _ = _run(capsys, [*root, "archetype", "list"])
    assert code == 0
    assert [a["name"] for a in json.loads(out)] == list(archetypes.SEED_NAMES)
    assert _run(capsys, [*root, "archetype", "add", "Surf", "Dick Dale"])[0] == 0
    assert _run(capsys, [*root, "archetype", "edit", "Surf", "Showman"])[0] == 0
    assert archetypes.get(store, "Surf").description == "Showman"
    ir = ir_dir / pipeline.REFERENCE_TONE / "0.wav"
    assert _run(capsys, [*root, "set-reference-ir", str(ir)])[0] == 0
    lb = recommend.load_library(store, np.ones(32))
    assert _run(capsys, [*root, "archetype", "golden", "Surf", lb.ids[0]])[0] == 0
    code, out, _ = _run(capsys, [*root, "recommend", "Surf", "--ir-dir", str(ir_dir)])
    assert code == 0
    got = json.loads(out)
    assert sorted(got["methods"]) == ["baseline", "high_dim"]
    assert [r["rank"] for r in got["methods"]["high_dim"]["top5"]] == [1, 2, 3, 4, 5]
    assert _run(capsys, [*root, "archetype", "ungolden", "Surf", lb.ids[0]])[0] == 0
    assert archetypes.get(store, "Surf").goldens == []


def test_tags_import_checks_the_file_against_the_library_before_writing(lib, capsys, tmp_path):
    store, _, root, _ = lib
    pid = sorted(pipeline.qtech_defects(store, pipeline.list_profiles(store)))[0]
    tag = {"archetype": "Blues_EoB_Vocal", "tier": "계열", "why": "w"}
    good = {pid: {"label": "one", "tags": [tag]}}
    path = tmp_path / "tags.json"
    path.write_text(json.dumps(good))
    code, out, _ = _run(capsys, [*root, "tags", "import", str(path)])
    assert (code, json.loads(out)) == (0, {"captures": len(good)})
    assert store.read_state("tags") == good
    # 라이브러리에 없는 프로파일·없는 파일은 에러이고, 저장된 태그는 그대로다
    path.write_text(json.dumps({"f" * 64: {"label": "x", "tags": []}}))
    code, _, err = _run(capsys, [*root, "tags", "import", str(path)])
    assert (code, "라이브러리에 없는 프로파일: ['ffffffffffff']" in err) == (cli.EXIT_ERROR, True)
    code, _, err = _run(capsys, [*root, "tags", "import", str(tmp_path / "none.json")])
    assert (code, "none.json" in err) == (cli.EXIT_ERROR, True)
    assert store.read_state("tags") == good


def test_label_writes_state_and_rejects_bad_label(lib, capsys):
    store, entries, root, _ = lib
    pid = entries[0].profile_id
    assert _run(capsys, [*root, "label", pid, "pedal"])[0] == 0
    assert store.read_state("labels") == {pid: "pedal"}
    with pytest.raises(SystemExit) as e:
        cli.main([*root, "label", pid, "studio"])
    assert e.value.code == 2


def test_gate0_decide_cli(lib, capsys):
    store, entries, root, ir_dir = lib
    _run(capsys, [*root, "set-reference-ir", str(ir_dir / pipeline.REFERENCE_TONE / "0.wav")])
    j = pipeline.gate0_judgments(store, pipeline.list_profiles(store))
    pid = next(p for p, d in j.items() if d.verdict == "needs_review")
    assert _run(capsys, [*root, "gate0", "decide", pid, "--decision", "pass"])[0] == 0
    assert pipeline.gate0_decisions(store) == {pid: "pass"}


def test_features_prints_named_vector(lib, capsys):
    store, entries, root, _ = lib
    e = by_name(entries)["cab-hit"]
    code, out, _ = _run(capsys, [*root, "features", e.profile_id])
    got = json.loads(out)
    assert code == 0
    assert list(got["high_dim"]) == list(features.NAMES)
    assert list(got["baseline"]) == list(features.BASELINE_NAMES)
    raw = pipeline.rank_measurement(store, e.profile_id)["features"]
    assert list(got["high_dim"].values()) == raw["high_dim"]


def test_report_command_writes_markdown(lib, capsys, tmp_path):
    _, _, root, ir_dir = lib
    out = tmp_path / "r.md"
    argv = [*root, "report", "--out", str(out), "--ir-dir", str(ir_dir)]
    assert _run(capsys, argv)[0] == 0
    rows = re.findall(r"^\| (\d+) \| ", out.read_text(), flags=re.M)
    assert rows == [str(i) for i in range(1, 17)]


def test_verify_proxy_and_hidden(lib, capsys, monkeypatch):
    store, _, root, ir_dir = lib
    monkeypatch.setattr(
        recommend,
        "hidden_golden",
        lambda lb, g: {m: {"trials": 3, "hits": 3, "rate": 1.0} for m in recommend.METHODS},
    )
    code, out, _ = _run(capsys, [*root, "verify", "proxy", "--ir-dir", str(ir_dir)])
    assert code == 0 and json.loads(out)["baseline"]["trials"] == 3
    code, out, _ = _run(capsys, [*root, "verify", "hidden", "--ir-dir", str(ir_dir)])
    assert code == 0
    assert json.loads(out)["high_dim"]["verification"]["status"] == "미검증(사용자 필요)"


def test_verify_spearman_is_no_longer_a_command(lib, capsys):
    _, _, root, _ = lib
    for extra in (["spearman"], ["hidden", "--sample"], ["hidden", "--ranks", "1,2"]):
        with pytest.raises(SystemExit) as e:
            cli.main([*root, "verify", *extra])
        assert e.value.code == 2


def test_commands_work_with_an_old_qtech_spearman_record_and_keep_it(lib, capsys, tmp_path):
    store, _, root, ir_dir = lib
    old = {"kind": "qtech_spearman", "rho": 0.4, "n": 15, "ir_sha256": "a" * 64}
    store.write_state("listening", [old])
    out = tmp_path / "r.md"
    ir = ["--ir-dir", str(ir_dir)]
    assert _run(capsys, [*root, "report", "--out", str(out), *ir])[0] == 0
    rows = re.findall(r"^\| (\d+) \| ", out.read_text(), flags=re.M)
    assert rows == [str(i) for i in range(1, 17)]
    assert _run(capsys, [*root, "verify", "hidden", *ir])[0] == 0
    assert store.read_state("listening") == [old]


def test_state_dir_option_separates_state(lib, capsys, tmp_path):
    store, _, root, _ = lib
    smoke = tmp_path / "smoke-state"
    smoke.mkdir()
    (smoke / "config.json").write_text((store.state_dir / "config.json").read_text())
    assert _run(capsys, [*root, "--state-dir", str(smoke), "archetype", "add", "X", "y"])[0] == 0
    assert archetypes.load(Store(root=store.root, state_dir=smoke))[-1].name == "X"
    assert store.read_state("archetypes") is None
