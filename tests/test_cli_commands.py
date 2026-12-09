"""`nam-map` 나머지 하위 명령: 상태 명령, 추천(요구사항 기준 서열), 리포트."""

import hashlib
import io
import json
import re
import sys
from pathlib import Path
from unittest.mock import ANY, create_autospec

import httpx
import numpy as np
import pytest
import soundfile as sf
from pipeline_fixtures import (
    build_library,
    by_name,
    drop_result_inputs,
    set_qtech_raw,
    write_retired_leftovers,
)

from nam_map import archetypes, cli, device, features, gate0, pipeline, qtech, ranking, t3k
from nam_map.store import Store

BLUES = "Blues_EoB_Vocal"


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


def _usable(store):
    return list(pipeline.usable_qtech(store, pipeline.list_profiles(store)))


def _tag(tier, why="근거"):
    return {"archetype": BLUES, "tier": tier, "why": why}


def test_recommend_prints_the_requirement_ranking_as_json(lib, capsys):
    store, _, root, ir_dir = lib
    _run(capsys, [*root, "set-reference-ir", str(ir_dir / pipeline.REFERENCE_TONE / "0.wav")])
    core, family, bad = _usable(store)[:3]
    set_qtech_raw(store, bad, ring_peak_db=qtech.FAIL_LINE["ring_peak_db"])
    archetypes.set_golden(store, BLUES, family)
    store.write_state(
        "tags",
        {
            family: {"label": "ODS", "tags": [_tag("계열", "Dumble 계보")]},
            core: {"label": "Twin", "tags": [_tag("핵심")]},
            bad: {"label": "bad", "tags": [_tag("핵심")]},
            "f" * 64: {"label": "gone", "tags": [_tag("핵심")]},  # 라이브러리에서 빠진 캡처
        },
    )
    want = ranking.rank(store, BLUES, pipeline.qtech_defects(store, pipeline.list_profiles(store)))
    rows = [
        {
            "rank": r.rank,
            "profile_id": r.profile_id,
            "label": r.label,
            "tier": r.tier,
            "fit": r.fit,
            "term_pct": list(r.term_pct),
            "why": r.why,
            "defects": list(r.defects),
            "golden": r.golden,
        }
        for r in want.rows
    ]
    # 등급 → 점수 순, 골든은 표시일 뿐 목록에 남고, 결함 캡처는 순위 없이 끝이다
    assert [(r["profile_id"], r["rank"], r["golden"], r["defects"]) for r in rows] == [
        (core, 1, False, []),
        (family, 2, True, []),
        (bad, None, False, ["ring_peak_db"]),
    ]
    code, out, _ = _run(capsys, [*root, "recommend", BLUES])
    assert (code, json.loads(out)) == (
        0,
        {"archetype": BLUES, "terms": list(want.terms), "stale": 1, "rows": rows},
    )
    for top in (1, 2, len(rows), len(rows) + 1):
        code, out, _ = _run(capsys, [*root, "recommend", BLUES, "--top", str(top)])
        got = json.loads(out)
        assert (code, got["rows"], got["stale"]) == (0, rows[:top], 1)


def test_recommend_without_tags_is_an_empty_ranking_and_exits_0(lib, capsys):
    store, _, root, _ = lib
    code, out, _ = _run(capsys, [*root, "recommend", BLUES])
    terms = [t.label for t in archetypes.get(store, BLUES).signature]
    assert (code, json.loads(out)) == (
        0,
        {"archetype": BLUES, "terms": terms, "stale": 0, "rows": []},
    )


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["recommend", "No_Such"], "없는 아키타입: 'No_Such'"),
        (["recommend", BLUES, "--top", "0"], "--top은 1 이상이어야 한다: 0"),
        (["recommend", BLUES, "--top", "-1"], "--top은 1 이상이어야 한다: -1"),
    ],
)
def test_recommend_rejects_an_unknown_archetype_and_a_top_below_one(lib, capsys, argv, message):
    _, _, root, _ = lib
    code, out, err = _run(capsys, [*root, *argv])
    assert (code, out, message in err) == (cli.EXIT_ERROR, "", True)


def test_archetype_commands(lib, capsys, tmp_path):
    store, _, root, ir_dir = lib
    code, out, _ = _run(capsys, [*root, "archetype", "list"])
    assert code == 0
    assert [a["name"] for a in json.loads(out)] == list(archetypes.SEED_NAMES)
    assert _run(capsys, [*root, "archetype", "add", "Surf", "Dick Dale"])[0] == 0
    assert _run(capsys, [*root, "archetype", "edit", "Surf", "Showman"])[0] == 0
    assert archetypes.get(store, "Surf").description == "Showman"
    sig = [{"label": "열린 초고역", "descriptor": "air", "prefer": "high"}]
    code, out, _ = _run(capsys, [*root, "archetype", "signature", "Surf", json.dumps(sig)])
    assert (code, json.loads(out)["signature"]) == (0, sig)
    code, _, err = _run(capsys, [*root, "archetype", "signature", "Surf", "[{"])
    assert code == 1
    assert "소리 특징은 JSON 목록이어야 한다" in err
    ir = ir_dir / pipeline.REFERENCE_TONE / "0.wav"
    assert _run(capsys, [*root, "set-reference-ir", str(ir)])[0] == 0
    pid = _usable(store)[0]
    assert _run(capsys, [*root, "archetype", "golden", "Surf", pid])[0] == 0
    assert [g.profile_id for g in archetypes.get(store, "Surf").goldens] == [pid]
    assert _run(capsys, [*root, "archetype", "ungolden", "Surf", pid])[0] == 0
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


@pytest.mark.parametrize("argv", [["recommend", BLUES], ["captures"], ["tags", "import"]])
def test_ranking_and_tagging_stop_while_captures_wait_for_evaluate(lib, capsys, tmp_path, argv):
    # 머지 직후처럼 결과가 낡으면 빈 순위·빈 목록·엉뚱한 사유 대신 할 일을 알리고 멈춘다
    store, _, root, _ = lib
    pid = sorted(pipeline.qtech_defects(store, pipeline.list_profiles(store)))[0]
    path = tmp_path / "tags.json"
    path.write_text(json.dumps({pid: {"label": "one", "tags": [_tag("계열")]}}))
    n = drop_result_inputs(store)
    argv = [*argv, str(path)] if argv[0] == "tags" else argv
    code, out, err = _run(capsys, [*root, *argv])
    want = f"측정 안 된 포함 프로파일 {n}개 — `nam-map evaluate`를 다시 실행해야 한다"
    assert (code, out, want in err) == (cli.EXIT_ERROR, "", True)
    assert store.read_state("tags") is None


def test_captures_and_merge_import_close_the_tagging_loop(lib, capsys, tmp_path):
    store, _, root, _ = lib
    taggable = sorted(pipeline.qtech_defects(store, pipeline.list_profiles(store)))
    code, out, _ = _run(capsys, [*root, "captures", "--untagged"])
    assert (code, sorted(c["profile_id"] for c in json.loads(out))) == (0, taggable)
    before = {taggable[1]: {"label": "two", "tags": []}}
    store.write_state("tags", before)
    path = tmp_path / "new.json"
    path.write_text(json.dumps({taggable[0]: {"label": "one", "tags": []}}))
    assert _run(capsys, [*root, "tags", "import", str(path), "--merge"])[0] == 0
    assert store.read_state("tags") == {**before, taggable[0]: {"label": "one", "tags": []}}
    code, out, _ = _run(capsys, [*root, "captures", "--untagged"])
    assert sorted(c["profile_id"] for c in json.loads(out)) == taggable[2:]


def test_label_writes_state_and_rejects_bad_label(lib, capsys):
    store, entries, root, _ = lib
    pid = entries[0].profile_id
    assert _run(capsys, [*root, "label", pid, "pedal"])[0] == 0
    assert store.read_state("labels") == {pid: "pedal"}
    with pytest.raises(SystemExit) as e:
        cli.main([*root, "label", pid, "studio"])
    assert e.value.code == 2


def test_gate0_decide_cli(lib, capsys):
    store, _, root, ir_dir = lib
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


def test_capture_prints_what_a_preset_needs(lib, capsys):
    store, entries, root, _ = lib
    pid = _usable(store)[0]
    e = next(e for e in entries if e.profile_id == pid)
    scalars, arrays = store.load_result(pid)
    gains = {"0.5": -25.43, "1.0": -2.06}  # 서브모델마다 다르게 — 키가 섞이면 드러난다
    for mv, g in gains.items():
        scalars["submodels"][mv]["loudness_gain_db"] = g
    store.save_result(pid, scalars, arrays)
    meta = json.loads(e.path.read_text())["metadata"]
    # 사람에게 보일 이름은 TONE3000 톤 제목 / 모델 이름이다(metadata의 장비 이름이 아니다)
    (e.path.parent / "tone.json").write_text('{"id": 1, "title": "Twin Pack"}')
    (e.path.parent / "models.json").write_text(json.dumps({e.path.stem: "Twin Vibrato 4"}))
    code, out, _ = _run(capsys, [*root, "capture", pid])
    got = json.loads(out)
    assert code == 0
    assert got == {
        "profile_id": pid,
        "name": "Twin Pack / Twin Vibrato 4",
        "file": e.path.relative_to(pipeline.library_dir(store)).as_posix(),
        "gear": {k: meta.get(k) for k in ("gear_type", "gear_make", "gear_model", "tone_type")},
        "output_trim_db": {
            mv: round(g - pipeline.OUTPUT_REF_GAIN_DB, 1) for mv, g in gains.items()
        },
    }
    # 더 큰 소리(맞추는 이득이 더 낮은 쪽)가 더 낮은 Output을 받는다
    assert got["output_trim_db"]["0.5"] < got["output_trim_db"]["1.0"]


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("unknown", "라이브러리에 없는 캡처"),
        ("pedal", "Gate 0 pass가 아닌 캡처"),  # 제외 — 측정하지 않는다
        ("cab-hit", "Gate 0 pass가 아닌 캡처"),  # 이 픽스처의 조정에서 needs_review
        ("no-result", "Gate 0 pass가 아닌 캡처"),  # 포함된 앰프인데 측정 결과가 없다
        ("defect", "결함 캡처는 프리셋에 넘기지 않는다"),
    ],
)
def test_capture_hands_over_only_usable_captures(lib, capsys, case, message):
    store, entries, root, _ = lib
    match case:
        case "unknown":
            pid = "0" * 64
        case "no-result":
            pid = _usable(store)[0]
            (store.results_dir / f"{pid}.json").unlink()
        case "defect":
            pid = _usable(store)[0]
            set_qtech_raw(store, pid, ring_peak_db=qtech.FAIL_LINE["ring_peak_db"])
        case _:
            pid = by_name(entries)[case].profile_id
    code, out, err = _run(capsys, [*root, "capture", pid])
    assert (code, out) == (1, "")
    assert f"{message}: {pid}" in err


def test_upload_sends_the_library_file_of_a_usable_capture(lib, capsys, monkeypatch):
    store, entries, root, _ = lib
    monkeypatch.delenv(
        cli.T3K_CLIENT_ENV, raising=False
    )  # 페달에 있는 톤이면 TONE3000에 묻지 않는다
    pid = _usable(store)[0]
    e = next(e for e in entries if e.profile_id == pid)
    put = create_autospec(device.upload, return_value=(f"{device.DEVICE_DIR}/1/2.nam", True))
    monkeypatch.setattr(device, "upload", put)
    code, out, _ = _run(capsys, [*root, "upload", pid])
    assert code == 0
    library = pipeline.library_dir(store)
    put.assert_called_once_with(library, e.path.relative_to(library).as_posix(), ANY)
    assert json.loads(out) == {
        "profile_id": pid,
        "device_path": put.return_value[0],
        "uploaded": put.return_value[1],
    }


def _upload_asking_tone3000(monkeypatch, tone_id: int) -> dict:
    """페달에 없는 톤이라 `device.upload`가 TONE3000 톤 정보를 묻는다. 받은 것을 담는다."""
    got = {}

    def upload(library, file, tone_info):
        got["tone"] = tone_info(tone_id)
        return f"{device.DEVICE_DIR}/{file}", True

    monkeypatch.setattr(device, "upload", create_autospec(device.upload, side_effect=upload))
    return got


def test_upload_gets_a_tone_the_pedal_lacks_from_tone3000(lib, capsys, monkeypatch):
    store, _, root, _ = lib
    monkeypatch.setenv(cli.T3K_CLIENT_ENV, "cid")
    tone = {"id": 7, "a2_models": [{"id": 70}]}
    client_cls = create_autospec(t3k.T3kClient)
    monkeypatch.setattr(t3k, "T3kClient", client_cls)
    pedal_tone = create_autospec(t3k.pedal_tone, return_value=tone)
    monkeypatch.setattr(t3k, "pedal_tone", pedal_tone)
    got = _upload_asking_tone3000(monkeypatch, 7)
    code, _, _ = _run(capsys, [*root, "upload", _usable(store)[0]])
    assert (code, got) == (0, {"tone": tone})
    # `t3k login`이 --root 아래에 둔 토큰을 쓴다(클라이언트 기본 경로가 아니다)
    token = store.root / "secrets" / "t3k_token.json"
    client_cls.assert_called_once_with(ANY, "cid", token_path=token)
    pedal_tone.assert_called_once_with(client_cls.return_value, 7)


def test_upload_needs_the_tone3000_client_id_only_to_send_a_tone(lib, capsys, monkeypatch):
    store, _, root, _ = lib
    monkeypatch.delenv(cli.T3K_CLIENT_ENV, raising=False)
    _upload_asking_tone3000(monkeypatch, 7)
    code, out, err = _run(capsys, [*root, "upload", _usable(store)[0]])
    assert (code, out) == (1, "")
    assert cli.T3K_CLIENT_ENV in err


def test_upload_names_the_tone_when_tone3000_fails(lib, capsys, monkeypatch):
    store, _, root, _ = lib
    monkeypatch.setenv(cli.T3K_CLIENT_ENV, "cid")
    missing = create_autospec(t3k.pedal_tone, side_effect=t3k.StatusError(404))
    monkeypatch.setattr(t3k, "pedal_tone", missing)
    _upload_asking_tone3000(monkeypatch, 87448)
    code, out, err = _run(capsys, [*root, "upload", _usable(store)[0]])
    assert (code, out) == (1, "")
    assert err == "오류: 페달에 없는 톤 87448의 TONE3000 정보를 받지 못했다: HTTP 404\n"


def test_upload_refuses_what_capture_refuses_before_touching_the_pedal(lib, capsys, monkeypatch):
    _, entries, root, _ = lib
    pid = by_name(entries)["pedal"].profile_id
    put = create_autospec(device.upload)
    monkeypatch.setattr(device, "upload", put)
    code, out, err = _run(capsys, [*root, "upload", pid])
    assert (code, out, put.call_count) == (1, "", 0)
    assert f"Gate 0 pass가 아닌 캡처: {pid}" in err


def test_upload_reports_a_pedal_error_as_a_domain_error(lib, capsys, monkeypatch):
    store, _, root, _ = lib
    pid = _usable(store)[0]
    put = create_autospec(device.upload, side_effect=device.AnagramError("페달 없음"))
    monkeypatch.setattr(device, "upload", put)
    code, out, err = _run(capsys, [*root, "upload", pid])
    assert (code, out, err) == (1, "", "오류: 페달 없음\n")


def test_serve_leaves_8765_to_the_pedal_studio():
    # anagram-tone-maker의 `cli.py studio` 기본 포트가 8765다
    assert cli.build_parser().parse_args(["serve"]).port == 8766


def test_report_command_writes_markdown(lib, capsys, tmp_path):
    _, _, root, _ = lib
    out = tmp_path / "r.md"
    assert _run(capsys, [*root, "report", "--out", str(out)])[0] == 0
    rows = re.findall(r"^\| (\d+) \| ", out.read_text(), flags=re.M)
    assert rows == [str(i) for i in range(1, 17)]


@pytest.mark.parametrize(
    "argv",
    [
        ["verify", "hidden"],
        ["verify", "proxy"],
        ["verify", "blind-make"],
        ["verify", "blind-grade"],
        ["recommend", BLUES, "--ir-dir", "x"],
        ["report", "--out", "x", "--ir-dir", "x"],
        ["serve", "--ir-dir", "x"],
    ],
)
def test_retired_commands_and_options_are_usage_errors(argv):
    with pytest.raises(SystemExit) as e:
        cli.build_parser().parse_args(argv)  # 명령을 실행하지 않고 인자만 읽는다
    assert e.value.code == 2


def test_report_requires_an_explicit_output_path(capsys):
    # 기본 경로가 없다 — 날짜가 박힌 파일을 조용히 덮어쓰지 않는다
    with pytest.raises(SystemExit) as e:
        cli.build_parser().parse_args(["report"])
    assert e.value.code == 2
    assert "--out" in capsys.readouterr().err


def test_commands_work_with_leftovers_of_retired_features_and_keep_them(lib, capsys, tmp_path):
    store, _, root, ir_dir = lib
    old, files = write_retired_leftovers(store)
    old = [{"kind": "qtech_spearman", "rho": 0.4, "n": 15, "ir_sha256": "a" * 64}, *old]
    store.write_state("listening", old)
    out = tmp_path / "r.md"
    assert _run(capsys, [*root, "report", "--out", str(out)])[0] == 0
    rows = re.findall(r"^\| (\d+) \| ", out.read_text(), flags=re.M)
    assert rows == [str(i) for i in range(1, 17)]
    assert [
        _run(capsys, [*root, *argv])[0] for argv in (["recommend", BLUES], ["archetype", "list"])
    ] == [0, 0]
    assert store.read_state("listening") == old
    # 옛 기록이 든 파일에도 새 기록이 덧붙는다
    ir = ir_dir / pipeline.REFERENCE_TONE / "0.wav"
    _run(capsys, [*root, "set-reference-ir", str(ir)])
    j = pipeline.gate0_judgments(store, pipeline.list_profiles(store))
    pid = next(p for p, d in j.items() if d.verdict == "needs_review")
    assert _run(capsys, [*root, "gate0", "decide", pid, "--decision", "pass"])[0] == 0
    sha = hashlib.sha256(ir.read_bytes()).hexdigest()
    new = {"kind": "gate0_decision", "profile_id": pid, "decision": "pass", "ir_sha256": sha}
    assert store.read_state("listening") == [*old, new]
    assert {path: path.read_bytes() for path in files} == files


def test_state_dir_option_separates_state(lib, capsys, tmp_path):
    store, _, root, _ = lib
    smoke = tmp_path / "smoke-state"
    smoke.mkdir()
    (smoke / "config.json").write_text((store.state_dir / "config.json").read_text())
    assert _run(capsys, [*root, "--state-dir", str(smoke), "archetype", "add", "X", "y"])[0] == 0
    assert archetypes.load(Store(root=store.root, state_dir=smoke))[-1].name == "X"
    assert store.read_state("archetypes") is None


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.mark.parametrize(
    ("stdin", "approved"),
    [
        (io.StringIO("승인\n"), False),  # 터미널이 아니다(에이전트·파이프)
        (_Terminal("아니\n"), False),
        (_Terminal("승인\n"), True),
    ],
)
def test_t3k_approve_needs_the_user_typing_at_a_terminal(
    lib, capsys, tmp_path, monkeypatch, stdin, approved
):
    store, _, root, _ = lib
    cand = tmp_path / "candidates.json"
    cand.write_text(t3k.make_candidates("clean", [5, 6], "search").model_dump_json())
    monkeypatch.setattr(sys, "stdin", stdin)
    code, _, err = _run(capsys, [*root, "t3k", "approve", "--candidates", str(cand)])
    written = (store.state_dir / "approvals.json").exists()
    assert (code == 0, written) == (approved, approved)
    assert ("[5, 6]" in err) == stdin.isatty()  # 터미널이면 승인할 목록을 먼저 보여 준다


def test_t3k_approve_refuses_a_candidates_file_changed_while_waiting(
    lib, capsys, tmp_path, monkeypatch
):
    store, _, root, _ = lib
    cand = tmp_path / "candidates.json"
    cand.write_text(t3k.make_candidates("clean", [5, 6], "search").model_dump_json())

    class SwapWhileWaiting(_Terminal):
        def readline(self, *args) -> str:  # 사용자가 읽는 동안 다른 쓰기가 목록을 바꾼다
            cand.write_text(t3k.make_candidates("clean", [7, 8], "search").model_dump_json())
            return "승인\n"

    monkeypatch.setattr(sys, "stdin", SwapWhileWaiting())
    code, _, err = _run(capsys, [*root, "t3k", "approve", "--candidates", str(cand)])
    assert (code, (store.state_dir / "approvals.json").exists()) == (1, False)
    assert "바뀌었다" in err


def test_t3k_approve_shows_the_archetype_with_control_characters_escaped(
    lib, capsys, tmp_path, monkeypatch
):
    _, _, root, _ = lib
    archetype = "clean\x1b[2K\rfake"  # 줄을 지우고 다른 글자로 덮으려는 이름
    cand = tmp_path / "candidates.json"
    cand.write_text(t3k.make_candidates(archetype, [5], "search").model_dump_json())
    monkeypatch.setattr(sys, "stdin", _Terminal("아니\n"))
    _, _, err = _run(capsys, [*root, "t3k", "approve", "--candidates", str(cand)])
    assert json.dumps(archetype, ensure_ascii=False) in err


@pytest.fixture
def t3k_net(tmp_path, monkeypatch):
    """t3k 네트워크 진입점을 모두 스텁으로 바꾸고 빈 작업 폴더에서 돈다.

    상대 경로 기본값(`local/...`)이 실제 토큰·후보 파일에 닿지 않게 한다. 스텁은 부르면 실패한다 —
    테스트가 필요한 것만 동작을 준다.
    """
    monkeypatch.chdir(tmp_path)
    stubs = {
        name: create_autospec(getattr(t3k, name), side_effect=AssertionError(f"{name} 호출"))
        for name in ("login", "search", "download", "T3kClient")
    }
    for name, stub in stubs.items():
        monkeypatch.setattr(t3k, name, stub)
    return stubs


@pytest.mark.parametrize("action", ["login", "search", "download"])
def test_t3k_network_actions_need_the_client_id(capsys, tmp_path, monkeypatch, t3k_net, action):
    monkeypatch.delenv(cli.T3K_CLIENT_ENV, raising=False)
    code, out, err = _run(capsys, ["--root", str(tmp_path / "local"), "t3k", action])
    assert (code, out, cli.T3K_CLIENT_ENV in err) == (1, "", True)
    assert [s.call_count for s in t3k_net.values()] == [0, 0, 0, 0]


def test_t3k_login_runs_the_browser_login_with_the_client_id(
    capsys, tmp_path, monkeypatch, t3k_net
):
    monkeypatch.setenv(cli.T3K_CLIENT_ENV, "cid")
    login = t3k_net["login"]
    login.side_effect = None
    code, out, _ = _run(capsys, ["--root", str(tmp_path / "local"), "t3k", "login"])
    login.assert_called_once()
    http, client_id = login.call_args.args
    assert (code, type(http), client_id) == (0, httpx.Client, "cid")
    assert json.loads(out) == {"token": str(tmp_path / "local" / "secrets" / "t3k_token.json")}


def _client_made_with(t3k_net, client_id: str):
    """T3kClient가 한 번, (httpx.Client, client_id)로 만들어졌다. 만든 객체를 돌려준다."""
    make = t3k_net["T3kClient"]
    make.assert_called_once()
    http, cid = make.call_args.args
    assert (type(http), cid) == (httpx.Client, client_id)
    return make.return_value


def test_t3k_search_writes_and_prints_the_candidates(capsys, tmp_path, monkeypatch, t3k_net):
    monkeypatch.setenv(cli.T3K_CLIENT_ENV, "cid")
    t3k_net["T3kClient"].side_effect = None
    search = t3k_net["search"]
    search.side_effect, search.return_value = None, [11, 12]
    cand = tmp_path / "new" / "candidates.json"  # 없는 폴더도 만든다
    argv = ["--root", str(tmp_path / "local"), "t3k", "search", "--query", "plexi"]
    argv += ["--gear", "amp-cab", "--archetype", "Plexi", "--candidates", str(cand)]
    code, out, _ = _run(capsys, argv)
    want = t3k.make_candidates("Plexi", [11, 12], "search")
    search.assert_called_once_with(_client_made_with(t3k_net, "cid"), "plexi", "amp-cab")
    assert code == 0
    assert t3k.Candidates.model_validate_json(cand.read_text()) == want
    assert json.loads(out) == want.model_dump(mode="json")


def test_t3k_download_reads_the_approvals_in_the_state_dir(capsys, tmp_path, monkeypatch, t3k_net):
    monkeypatch.setenv(cli.T3K_CLIENT_ENV, "cid")
    t3k_net["T3kClient"].side_effect = None
    download = t3k_net["download"]
    download.side_effect, download.return_value = None, []
    store = Store(tmp_path / "local")
    cand = tmp_path / "candidates.json"
    argv = ["--root", str(store.root), "t3k", "download", "--candidates", str(cand)]
    code, out, _ = _run(capsys, argv)
    client = _client_made_with(t3k_net, "cid")
    approvals = store.state_dir / "approvals.json"
    download.assert_called_once_with(client, cand, approvals, root=store.root / "t3k")
    assert (code, json.loads(out)) == (0, [])


# 실사용 토큰·라이브러리 위치 — `--root` 없이 부르면 이전과 정확히 같아야 한다
T3K_PATHS = {
    "token": Path("local/secrets/t3k_token.json"),
    "root": Path("local/t3k"),
    "candidates": Path("local/t3k/candidates.json"),
    "approvals": Path("local/state/approvals.json"),
}


@pytest.mark.parametrize(
    ("argv", "paths"),
    [
        ([], T3K_PATHS),
        (["--root", "other"], {k: Path("other", *p.parts[1:]) for k, p in T3K_PATHS.items()}),
    ],
    ids=["default-root", "other-root"],
)
def test_t3k_token_candidates_and_download_root_follow_the_root(
    capsys, monkeypatch, t3k_net, argv, paths
):
    monkeypatch.setenv(cli.T3K_CLIENT_ENV, "cid")
    for stub in t3k_net.values():
        stub.side_effect = None
    login, make = t3k_net["login"], t3k_net["T3kClient"]
    search, download = t3k_net["search"], t3k_net["download"]
    search.return_value, download.return_value = [11], []

    _, out, _ = _run(capsys, [*argv, "t3k", "login"])
    assert login.call_args.kwargs == {"token_path": paths["token"]}
    assert json.loads(out) == {"token": str(paths["token"])}
    _run(capsys, [*argv, "t3k", "search"])  # 작업 폴더(fixture의 tmp_path) 기준
    written = t3k.Candidates.model_validate_json(paths["candidates"].read_text(encoding="utf-8"))
    assert written == t3k.make_candidates("", [11], "search")
    monkeypatch.setattr(sys, "stdin", _Terminal("승인\n"))
    _run(capsys, [*argv, "t3k", "approve"])  # 기본 후보 파일을 승인한다
    approvals = json.loads(paths["approvals"].read_text(encoding="utf-8"))["approvals"]
    digest = hashlib.sha256(paths["candidates"].read_bytes()).hexdigest()
    assert [r["candidates_sha256"] for r in approvals] == [digest]
    _run(capsys, [*argv, "t3k", "download"])
    download.assert_called_once_with(
        make.return_value, paths["candidates"], paths["approvals"], root=paths["root"]
    )
    assert [c.kwargs for c in make.call_args_list] == [{"token_path": paths["token"]}] * 2
