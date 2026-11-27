"""M7 스모크: `local/` 데이터로 모든 하위 명령(t3k 제외)을 한 번씩 돌린다.

- 상태는 `local/smoke-state/`(사용자 상태 `local/state/`는 건드리지 않음). 결과·조정은 `local/`을
  공유하지만 조정은 결정적이라 같은 값을 다시 쓴다. Gate 0 채점은 리허설(조정용 절반)만 한다.
- 아키타입은 대리 아키타입(같은 gear_make+gear_model ≥ 3)으로 채운다.
- 렌더·서버는 코드로 합성한 DI와 로컬 IR 710732로 돌린다 — "스모크 — 기준 IR 아님".
- 블라인드·Spearman 답은 기계가 넣은 값이다(명령 동작 확인용, 청취 결과 아님).
결과(종료 코드 집계)는 `local/verify/smoke.json`.

    uv run python scripts/smoke_m7.py
"""

import json
import shutil
import sys
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np
import soundfile as sf

from nam_map import cli, dsp, pipeline, recommend, verify, web
from nam_map.store import Store, write_json_atomic

ROOT = Path("local")
STATE = ROOT / "smoke-state"
LIB = ROOT / "t3k/neural-models-t3k"
SMOKE_IR = ROOT / "t3k/irs-t3k/82871/710732.wav"
NOTE = "스모크 — 기준 IR 아님(710732), 합성 DI, 상태 local/smoke-state, 청취 답은 기계 입력"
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


def main() -> int:
    start = time.monotonic()
    stop = threading.Event()
    threading.Thread(target=heartbeat, args=(start, stop), daemon=True).start()
    shutil.rmtree(STATE, ignore_errors=True)  # 스모크 전용 임시 상태 — 매번 새로 시작
    STATE.mkdir(parents=True)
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

    w = dsp.reference_band_weights(pipeline.reference_irs(pipeline.DEFAULT_IR_DIR))
    lb = recommend.load_library(store, w)
    run("features", "features", lb.ids[0])
    run("archetype list", "archetype", "list")
    groups = recommend.proxy_groups(store, lb)
    for i, (gear, ids) in enumerate(groups.items()):
        name = f"proxy_{i:02d}"
        run("archetype add", "archetype", "add", name, f"대리: {gear}")
        for pid in ids:
            run("archetype golden", "archetype", "golden", name, pid)
    run("archetype edit", "archetype", "edit", "proxy_00", "대리(수정 확인)")
    run("recommend", "recommend", "proxy_00")
    run("recommend(golden 없음)", "recommend", "Clean_Glassy_Funk")
    run("verify hidden", "verify", "hidden")
    run("verify proxy", "verify", "proxy")
    hidden = verify.hidden(store, w)
    passed = [
        m for m in recommend.METHODS if hidden[m]["rate"] >= 0.7 and hidden[m]["trials"] >= 10
    ]
    expected = {"recommend(golden 없음)": 3}
    if not passed:
        expected["verify blind-make"] = 1  # 자동 검증 미통과 방식은 시행을 만들지 않는다(설계)
    method = passed[0] if passed else "baseline"
    if run("verify blind-make", "verify", "blind-make", "--method", method) == 0:
        ts = verify.load_blind(store, method)
        answers = ",".join(t.options[0] for t in ts.trials)
        run("verify blind-grade", "verify", "blind-grade", "--method", method, "--answers", answers)
    run("verify spearman --sample", "verify", "spearman", "--sample")
    ranks = ",".join(str(r) for r in range(1, 16))
    run("verify spearman --ranks", "verify", "spearman", "--ranks", ranks)
    run("label", "label", lb.ids[0], "amp")
    judg = pipeline.gate0_judgments(store, pipeline.list_profiles(store))
    review = next(p for p, d in judg.items() if d.verdict == "needs_review")
    run("gate0 decide", "gate0", "decide", review, "--decision", "cab")
    run("archetype ungolden", "archetype", "ungolden", "proxy_00", groups[next(iter(groups))][0])

    server = web.make_server(store, w, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://{web.HOST}:{server.server_address[1]}"
    for path in ("/", "/gate0", "/archetypes", "/recommend?archetype=proxy_00", "/qtech"):
        with urllib.request.urlopen(base + path) as r:
            codes[f"serve {path}"] = 0 if r.status == 200 else r.status
    with urllib.request.urlopen(f"{base}/audio/{lb.ids[0]}") as r:
        codes["serve /audio"] = 0 if r.read()[:4] == b"RIFF" else 1
    server.shutdown()
    server.server_close()
    run("report", "report", "--out", str(STATE / "report.md"))

    stop.set()
    summary = {
        "commands": codes,
        "note": NOTE,
        "expected_nonzero": expected,
        "elapsed_s": round(time.monotonic() - start),
    }
    write_json_atomic(ROOT / "verify/smoke.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    bad = {k: c for k, c in codes.items() if c != summary["expected_nonzero"].get(k, 0)}
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
