"""`nam-map` CLI: 하위 명령이 엔진 함수에 닿고, 사용 오류가 종료 코드로 구분된다."""

import hashlib
import json
import threading
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fixtures import a2_dict, write_nam

from nam_map import cli, gate0, pipeline, web
from nam_map.store import Store


@pytest.fixture(autouse=True)
def _isolated_cwd(tmp_path, monkeypatch):
    # cwd 기준 기본값(local/...)이 gitignore 된 실데이터에 닿지 못하게 한다(클린 체크아웃 조건)
    monkeypatch.chdir(tmp_path)


def test_cli_tests_run_in_empty_cwd_so_local_data_is_unreachable(tmp_path):
    # autouse chdir 가 빠지면 cwd 가 저장소 루트로 돌아가 local/ 유무에 따라 결과가 갈린다
    assert Path.cwd() == tmp_path
    assert sorted(p.name for p in Path.cwd().iterdir()) == []


def _ir_dir(tmp_path):
    d = tmp_path / "irs"
    for i, h in enumerate(gate0.synth_cab_responses(2)):
        (d / pipeline.REFERENCE_TONE).mkdir(parents=True, exist_ok=True)
        sf.write(d / pipeline.REFERENCE_TONE / f"{i}.wav", h.astype(np.float32), 48000)
    return d


def test_evaluate_measures_included_and_reports_counts(tmp_path, capsys):
    lib = tmp_path / "lib"
    amp = write_nam(lib, a2_dict(metadata={"gear_type": "amp", "gear_make": "A"}), "t1", "a.nam")
    write_nam(lib, a2_dict(metadata={"gear_type": "pedal"}, seed=5), "t2", "p.nam")
    write_nam(lib, "{broken", "t3", "x.nam")
    root = tmp_path / "local"
    argv = ["--root", str(root), "evaluate", str(lib), "--ir-dir", str(_ir_dir(tmp_path))]
    assert cli.main([*argv, "--workers", "1"]) == 0
    pid = hashlib.sha256(amp.read_bytes()).hexdigest()
    store = Store(root=root)
    assert sorted(p.stem for p in store.results_dir.glob("*.json")) == [pid]
    scalars, arrays = store.load_result(pid)
    assert sorted(scalars["submodels"]) == ["0.5", "1.0"]
    assert sorted(scalars["submodels"]["1.0"]) == ["features", "gate0", "loudness_gain_db", "qtech"]
    assert list(arrays) == [pipeline.S2_ARRAY]
    out = json.loads(capsys.readouterr().out)
    assert out == {"included": 1, "excluded": 1, "failed": 1, "measured": 1, "cached": 0}
    first = pipeline.read_eval_log(store)
    assert first["last_measuring_run"] == {
        "elapsed_s": first["elapsed_s"],
        "workers": 1,
        "measured": 1,
    }
    # 전부 캐시인 재실행은 측정 실행 기록을 덮어쓰지 않는다
    assert cli.main([*argv, "--workers", "2"]) == 0
    again = pipeline.read_eval_log(store)
    assert (again["measured"], again["workers"]) == (0, 2)
    assert again["last_measuring_run"] == first["last_measuring_run"]


def test_usage_error_exit_code_is_2(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["no-such-command"])
    assert e.value.code == 2


def test_oserror_is_a_domain_error_exit_1(tmp_path, capsys):
    assert cli.main(["--root", str(tmp_path), "set-di", str(tmp_path)]) == 1  # 디렉터리를 파일로
    assert "오류" in capsys.readouterr().err


def test_domain_error_exit_code_is_1_with_message(tmp_path, capsys):
    argv = ["--root", str(tmp_path), "gate0", "calibrate", "--ir-dir", str(_ir_dir(tmp_path))]
    assert cli.main(argv) == 1
    assert "evaluate" in capsys.readouterr().err


def test_default_ir_dir_is_cwd_relative_and_missing_in_clean_checkout(tmp_path, capsys):
    lib = tmp_path / "lib"
    write_nam(lib, a2_dict(metadata={"gear_type": "amp"}), "t1", "a.nam")
    root = tmp_path / "root"
    evaluate = ["--root", str(root), "evaluate", str(lib), "--ir-dir", str(_ir_dir(tmp_path))]
    assert cli.main([*evaluate, "--workers", "1"]) == 0
    capsys.readouterr()
    assert cli.main(["--root", str(root), "gate0", "calibrate"]) == 1
    assert f"오류: IR 없음: {pipeline.DEFAULT_IR_DIR}" in capsys.readouterr().err


def test_gate0_calibrate_asks_for_evaluate_before_touching_ir_dir(tmp_path, capsys):
    # 평가 전(IR 폴더도 없음): 사용자가 먼저 할 일(evaluate)이 IR 오류에 가려지면 안 된다
    missing_ir = tmp_path / "no-such-irs"
    assert (
        cli.main(["--root", str(tmp_path), "gate0", "calibrate", "--ir-dir", str(missing_ir)]) == 1
    )
    err = capsys.readouterr().err
    assert err == "오류: 라이브러리 경로가 없다 — `nam-map evaluate <dir>`를 먼저 실행해야 한다\n"


def test_prerender_prints_what_it_made(tmp_path, capsys):
    assert cli.main(["--root", str(tmp_path / "root"), "prerender"]) == 0
    assert capsys.readouterr().out == "소리 미리 만들기: 기준 IR·클립 없음\n"


class _OneShotServer:
    """`serve`가 부르는 서버 자리: 뒤에서 미리 만들기가 한 번 돌 때까지 기다렸다가 끝난다."""

    server_address = ("127.0.0.1", 8766)

    def __init__(self, ran: threading.Event) -> None:
        self.ran, self.closed = ran, False

    def serve_forever(self) -> None:
        assert self.ran.wait(5)

    def server_close(self) -> None:
        self.closed = True


def test_serve_keeps_the_player_sounds_made_in_the_background(tmp_path, monkeypatch, capsys):
    ran = threading.Event()
    seen = []

    def prerender(store, log):
        seen.append(store.root)
        log(web.PRERENDER_IDLE)  # 할 일이 없던 회차는 서버 로그에 남기지 않는다
        log("소리 미리 만들기: 새로 1개, 실패 0개")
        ran.set()
        return 1

    server = _OneShotServer(ran)
    monkeypatch.setattr(web, "prerender", prerender)
    monkeypatch.setattr(web, "make_server", lambda store, port: server)
    assert cli.main(["--root", str(tmp_path / "root"), "serve"]) == 0
    assert (seen, server.closed) == ([tmp_path / "root"], True)
    assert capsys.readouterr().out == (
        "http://127.0.0.1:8766/\n소리 미리 만들기: 새로 1개, 실패 0개\n"
    )
