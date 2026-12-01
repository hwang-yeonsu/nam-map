"""M7 스모크: `local/` 데이터로 모든 하위 명령(t3k 제외)을 한 번씩 돌린다.

- 루트는 `local/smoke/`다. 상태·조정·결함·평가 기록을 거기에 쓰고, 측정 결과(`local/results`)만
  링크로 공유한다(다시 재지 않게). 사용자의 조정·결함·상태는 건드리지 않고, 끝에 해시로 확인한다
  (이슈 #6: 예전엔 조정을 Gate 0 결정 없이 다시 써서 실제 Q_tech 조정을 바꿀 수 있었다).
  Gate 0 채점은 리허설(조정용 절반)만 한다.
- 아키타입 추가·수정·골든은 스모크 전용 아키타입 `smoke`로 한다. 태그가 없어 `recommend`의
  서열은 비어 있다(종료 코드만 본다).
- 렌더·서버는 코드로 합성한 DI와 로컬 IR 710732로 돌린다 — "스모크 — 기준 IR 아님".
- Gate 0 결정은 기계가 넣은 값이다(명령 동작 확인용, 청취 결과 아님).
결과(종료 코드 집계)는 `local/verify/smoke.json`(리포트 16행이 읽는다).

    uv run python scripts/smoke_m7.py
"""

import hashlib
import json
import shutil
import sys
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf

from nam_map import cli, dsp, pipeline, web
from nam_map.store import Store, write_json_atomic

LOCAL = Path("local")
ROOT = LOCAL / "smoke"
STATE = ROOT / "state"
LIB = LOCAL / "t3k/neural-models-t3k"
SMOKE_IR = LOCAL / "t3k/irs-t3k/82871/710732.wav"
NOTE = "스모크 — 기준 IR 아님(710732), 합성 DI, 루트 local/smoke, 청취 답은 기계 입력"
codes: dict[str, int] = {}


def heartbeat(start: float, stop: threading.Event) -> None:
    while not stop.wait(60):
        print(f"[heartbeat] {time.monotonic() - start:.0f}s elapsed", flush=True)


def run(name: str, *argv: str) -> int:
    t = time.monotonic()
    code = cli.main(["--root", str(ROOT), "--state-dir", str(STATE), *argv])
    if codes.get(name, 0) == 0:  # 같은 명령을 여러 번 부르면 첫 실패를 남긴다
        codes[name] = code
    print(f"[smoke] {name}: exit {code} ({time.monotonic() - t:.0f}s)", flush=True)
    return code


def untouched() -> dict[str, str]:
    """스모크가 바꾸면 안 되는 사용자 파일(조정·결함·평가 기록·상태)의 내용 해시."""
    dirs = ("calibration", "defects", "state")
    files = [p for d in dirs for p in sorted((LOCAL / d).rglob("*")) if p.is_file()]
    # 사용자 서버(nam-map-serve)가 재생마다 덧붙이는 기록은 스모크와 무관하게 바뀔 수 있다
    files = [p for p in files if p.name != "listening.json"]
    files.append(LOCAL / "evaluate_log.json")
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.exists()}


def main() -> int:
    start = time.monotonic()
    stop = threading.Event()
    threading.Thread(target=heartbeat, args=(start, stop), daemon=True).start()
    before = untouched()
    shutil.rmtree(ROOT, ignore_errors=True)  # 스모크 전용 루트를 새로. 안의 링크는 따라가지 않는다
    STATE.mkdir(parents=True)
    for shared in ("results", "di", "gate0_reference"):  # 결과는 재지 않게, 나머지는 읽기만
        (ROOT / shared).symlink_to((LOCAL / shared).resolve(strict=True))
    store = Store(root=ROOT, state_dir=STATE)
    di = STATE / "di_synth.wav"
    t = np.arange(4 * dsp.FS) / dsp.FS
    sf.write(di, (0.3 * np.sin(2 * np.pi * 110 * t) * np.exp(-t)).astype(np.float32), dsp.FS)

    run("evaluate", "evaluate", str(LIB))
    run("gate0 calibrate", "gate0", "calibrate")
    run("qtech calibrate", "qtech", "calibrate")
    run("gate0 score(rehearsal)", "gate0", "score", "--rehearsal", str(STATE / "rehearsal"))
    run("defects run", "defects", "run", "--half", "scoring")
    run("set-reference-ir", "set-reference-ir", str(SMOKE_IR))
    run("set-di", "set-di", str(di))

    pid = next(iter(pipeline.usable_qtech(store, pipeline.list_profiles(store))))
    run("features", "features", pid)
    run("archetype list", "archetype", "list")
    run("archetype add", "archetype", "add", "smoke", "스모크")
    run("archetype golden", "archetype", "golden", "smoke", pid)
    run("archetype edit", "archetype", "edit", "smoke", "스모크(수정 확인)")
    run("recommend", "recommend", "smoke")
    run("label", "label", pid, "amp")
    judg = pipeline.gate0_judgments(store, pipeline.list_profiles(store))
    review = next(p for p, d in judg.items() if d.verdict == "needs_review")
    run("gate0 decide", "gate0", "decide", review, "--decision", "cab")
    run("archetype ungolden", "archetype", "ungolden", "smoke", pid)

    server = web.make_server(store, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://{web.HOST}:{server.server_address[1]}"
    for path in ("/", "/gate0", "/archetypes"):
        with urllib.request.urlopen(base + path) as r:
            codes[f"serve {path}"] = 0 if r.status == 200 else r.status
    with urllib.request.urlopen(f"{base}/audio/{pid}") as r:
        codes["serve /audio"] = 0 if r.read()[:4] == b"RIFF" else 1
    server.shutdown()
    server.server_close()
    run("report", "report", "--out", str(STATE / "report.md"))

    codes["사용자 조정·결함·평가 기록·상태 그대로"] = 0 if untouched() == before else 1
    stop.set()
    summary = {"commands": codes, "note": NOTE, "elapsed_s": round(time.monotonic() - start)}
    write_json_atomic(LOCAL / "verify/smoke.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 1 if any(codes.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
