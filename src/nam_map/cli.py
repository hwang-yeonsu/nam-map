"""`nam-map` 진입점. 출력은 JSON(집계·결과)이고, 오류는 stderr + 종료 코드.

종료 코드: 0 성공, 1 도메인 오류(입력·상태 부족 등), 2 argparse 사용 오류.
"""

import argparse
import hashlib
import json
import os
import sys
import threading
import time
import traceback
import unicodedata
from collections import Counter
from dataclasses import asdict
from functools import partial
from pathlib import Path

from nam_map import (
    archetypes,
    device,
    features,
    gate0,
    pipeline,
    ranking,
    render,
    report,
    runner,
    t3k,
    verify,
    web,
)
from nam_map.models import AdmissionStatus
from nam_map.nam_file import validate_labels
from nam_map.store import Store

EXIT_ERROR = 1
PRERENDER_EVERY = 300  # 초 — 새로 받은 캡처의 재생 소리가 이만큼 안에 채워진다
T3K_CLIENT_ENV = "T3K_CLIENT_ID"


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _store(a: argparse.Namespace) -> Store:
    return Store(root=a.root, state_dir=a.state_dir)


def _defects_dir(a, store: Store) -> Path:
    return store.root / "defects" if a.out is None else a.out


# ---- 평가·조정·채점·결함 ----


def cmd_evaluate(a, store: Store) -> None:
    records = pipeline.evaluate(a.dir, store, a.ir_dir, a.workers)
    status = Counter(r.admission.status for r in records)
    _print(
        {
            "included": status[AdmissionStatus.INCLUDED],
            "excluded": status[AdmissionStatus.EXCLUDED],
            "failed": status[AdmissionStatus.FAILED],
            "measured": pipeline.read_eval_log(store)["measured"],
            "cached": sum(r.cached for r in records),
        }
    )


def cmd_gate0(a, store: Store) -> None:
    match a.action:
        case "calibrate":
            pipeline.list_profiles(store)  # 평가 선행 여부를 IR 폴더보다 먼저 확인(fail fast)
            real, excluded = pipeline.cab_irs(a.ir_dir)
            pipeline.calibrate_gate0(store, real, gate0.synth_cab_responses(), excluded)
            _print(store.read_calibration("gate0"))
        case "score" if a.rehearsal:
            real, _ = pipeline.cab_irs(a.ir_dir)
            _print(verify.score_gate0(store, rehearsal_dir=a.rehearsal, real_irs=real))
        case "score":
            _print(verify.score_gate0(store))
        case "decide":
            if not (a.profile_id and a.decision):
                raise ValueError("gate0 decide에는 profile_id와 --decision pass|cab이 필요하다")
            _, ir_sha = render.reference_ir(store)
            pipeline.decide_gate0(store, a.profile_id, a.decision, ir_sha)
            _print({"profile_id": a.profile_id, "decision": a.decision, "ir_sha256": ir_sha})


def cmd_qtech(a, store: Store) -> None:
    pipeline.calibrate_qtech(store)
    _print(store.read_calibration("qtech_meta"))


def cmd_defects(a, store: Store) -> None:
    measure_fn = partial(verify.measure_defects, tuple(pipeline.reference_irs(a.ir_dir)))
    _print(verify.run_defects(store, a.half, _defects_dir(a, store), measure_fn, a.workers))


def cmd_features(a, store: Store) -> None:
    f = pipeline.rank_measurement(store, a.profile_id)["features"]
    _print(
        {
            "high_dim": dict(zip(features.NAMES, f["high_dim"], strict=True)),
            "baseline": dict(zip(features.BASELINE_NAMES, f["baseline"], strict=True)),
        }
    )


def cmd_capture(a, store: Store) -> None:
    info = pipeline.capture_info(store, a.profile_id)  # 넘길 수 없는 캡처는 여기서 거절된다
    p = next(p for p in pipeline.list_profiles(store) if p.profile_id == a.profile_id)
    _print({"name": ranking.display_names(store, [p])[a.profile_id], **info})


def cmd_upload(a, store: Store) -> None:
    file = pipeline.capture_info(store, a.profile_id)["file"]

    def tone_info(tone_id: int) -> dict:
        """페달에 없는 톤을 보낼 때만 TONE3000에 묻는다 — 이미 있는 톤은 로그인 없이 경로를 준다."""
        import httpx  # 실제 네트워크는 이때만 쓴다

        client_id = _client_id()
        try:
            with httpx.Client(timeout=60) as http:
                client = t3k.T3kClient(http, client_id, token_path=_token_path(store))
                return t3k.pedal_tone(client, tone_id)
        except t3k.T3kError as e:
            msg = f"페달에 없는 톤 {tone_id}의 TONE3000 정보를 받지 못했다: {e}"
            raise t3k.T3kError(msg) from e

    device_path, uploaded = device.upload(pipeline.library_dir(store), file, tone_info)
    _print({"profile_id": a.profile_id, "device_path": device_path, "uploaded": uploaded})


# ---- 아키타입·추천 ----


def cmd_archetype(a, store: Store) -> None:
    match a.action:
        case "list":
            _print([x.model_dump(mode="json") for x in archetypes.load(store)])
            return
        case "add":
            archetypes.add(store, a.name, a.value)
        case "edit":
            archetypes.edit(store, a.name, a.value)
        case "golden":
            archetypes.set_golden(store, a.name, a.value)
        case "ungolden":
            archetypes.remove_golden(store, a.name, a.value)
        case "signature":
            try:
                data = json.loads(a.value)
            except (TypeError, json.JSONDecodeError) as e:
                raise ValueError(f"아키타입 특징은 JSON 목록이어야 한다: {e}") from e
            ranking.set_signature(store, a.name, data)
    _print(archetypes.get(store, a.name).model_dump(mode="json"))


def _measured_defects(store: Store) -> dict[str, tuple[str, ...]]:
    # 측정 안 된 캡처는 순위·태그 대상에서 조용히 빠진다 — 빈 결과 대신 멈춘다
    profiles = pipeline.list_profiles(store)
    pipeline.require_measured(profiles)
    return pipeline.qtech_defects(store, profiles)


def cmd_tags(a, store: Store) -> None:
    defects = _measured_defects(store)
    data = json.loads(a.file.read_text(encoding="utf-8"))
    n = ranking.import_tags(store, data, defects, merge=a.merge)
    _print({"captures": n})


def cmd_captures(a, store: Store) -> None:
    defects = _measured_defects(store)
    _print(ranking.captures(store, defects, untagged=a.untagged))


def cmd_recommend(a, store: Store) -> None:
    if a.top is not None and a.top < 1:
        raise ValueError(f"--top은 1 이상이어야 한다: {a.top}")
    defects = _measured_defects(store)
    out = asdict(ranking.rank(store, a.archetype, defects))
    _print({**out, "rows": out["rows"][: a.top]})


def cmd_report(a, store: Store) -> None:
    md = report.write(store, _defects_dir(a, store), a.report_out)
    _print({"path": str(a.report_out), "lines": md.count("\n")})


# ---- 상태·화면 ----


def cmd_label(a, store: Store) -> None:
    labels = {**(store.read_state("labels") or {}), a.profile_id: a.label}
    validate_labels(labels)
    store.write_state("labels", labels)
    _print({a.profile_id: a.label})


def cmd_set_reference_ir(a, store: Store) -> None:
    render.set_reference_ir(store, a.path)
    _print(dict(zip(("path", "sha256"), map(str, render.reference_ir(store)), strict=True)))


def cmd_set_di(a, store: Store) -> None:
    render.set_di(store, a.path)
    _print(dict(zip(("path", "sha256"), map(str, render.di_clip(store)), strict=True)))


def _say(message: str) -> None:
    print(message, flush=True)


def cmd_prerender(a, store: Store) -> None:
    web.prerender(store, _say)


def _say_unless_idle(message: str) -> None:
    if message != web.PRERENDER_IDLE:
        _say(message)


def _keep_rendered(store: Store) -> None:
    """서버가 도는 동안 새 캡처·클립의 재생 소리를 채운다(할 일이 없던 회차는 적지 않는다)."""
    while True:
        try:
            web.prerender(store, _say_unless_idle)
        except Exception:  # 다음 회차에 다시 본다 — 서버는 계속 뜬다
            traceback.print_exc()
        time.sleep(PRERENDER_EVERY)


def cmd_serve(a, store: Store) -> None:
    server = web.make_server(store, a.port)
    print(f"http://{web.HOST}:{server.server_address[1]}/", flush=True)
    threading.Thread(target=_keep_rendered, args=(store,), daemon=True).start()
    try:
        server.serve_forever()
    finally:
        server.server_close()


def _confirm_at_terminal(c: t3k.Candidates) -> None:
    """다운로드 승인은 사람이 터미널에서 목록을 보고 '승인'을 입력해야 기록된다."""
    if sys.stdin is None or not sys.stdin.isatty():
        raise ValueError("t3k approve는 사용자가 터미널에서 직접 실행한다(에이전트·파이프 불가)")
    name = json.dumps(c.archetype, ensure_ascii=False)  # 제어 문자로 줄을 덮지 못하게 이스케이프
    print(f"후보: 아키타입 {name}, 톤 {len(c.tone_ids)}개 {c.tone_ids}", file=sys.stderr)
    print("다운로드를 승인하려면 '승인'을 입력: ", end="", file=sys.stderr, flush=True)
    if unicodedata.normalize("NFC", sys.stdin.readline().strip()) != "승인":
        raise ValueError("승인하지 않았다 — 아무것도 기록하지 않았다")


def _client_id() -> str:
    if not (client_id := os.environ.get(T3K_CLIENT_ENV)):
        raise ValueError(f"TONE3000 client_id가 없다 — 환경 변수 {T3K_CLIENT_ENV}를 설정할 것")
    return client_id


def _token_path(store: Store) -> Path:
    # --root 아래에 둔다. 기본값(local)이면 이전 경로(local/secrets/…) 그대로다
    return store.root / "secrets" / "t3k_token.json"


def cmd_t3k(a, store: Store) -> None:
    import httpx  # 실제 네트워크는 사용자가 직접 돌리는 명령에서만 쓴다

    approvals = store.state_dir / "approvals.json"
    token, root = _token_path(store), store.root / "t3k"
    candidates = a.candidates or root / "candidates.json"
    if a.action == "approve":
        raw = candidates.read_bytes()  # 보여 준 바로 이 내용만 승인한다
        _confirm_at_terminal(t3k.Candidates.model_validate_json(raw))
        digest = hashlib.sha256(raw).hexdigest()
        _print(t3k.approve(candidates, approvals, expected_sha256=digest).model_dump(mode="json"))
        return
    client_id = _client_id()
    with httpx.Client(timeout=60) as http:
        match a.action:
            case "login":
                t3k.login(http, client_id, token_path=token)
                _print({"token": str(token)})
            case "search":
                client = t3k.T3kClient(http, client_id, token_path=token)
                ids = t3k.search(client, a.query, a.gear)
                c = t3k.make_candidates(a.archetype, ids, "search")
                candidates.parent.mkdir(parents=True, exist_ok=True)
                candidates.write_text(c.model_dump_json(indent=2), encoding="utf-8")
                _print(c.model_dump(mode="json"))
            case "download":
                client = t3k.T3kClient(http, client_id, token_path=token)
                res = t3k.download(client, candidates, approvals, root=root)
                _print([r.model_dump(mode="json") for r in res])


# ---- 파서 ----


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nam-map", description="NAM A2 품질 평가·톤 추천")
    p.add_argument("--root", type=Path, default=Path("local"), help="결과·조정 저장 루트")
    p.add_argument("--state-dir", type=Path, default=None, help="state 디렉터리(기본 ROOT/state)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def ir_dir(sp):
        sp.add_argument("--ir-dir", type=Path, default=pipeline.DEFAULT_IR_DIR)

    def workers(sp):
        sp.add_argument("--workers", type=int, default=runner.DEFAULT_WORKERS)

    s = sub.add_parser("evaluate", help="라이브러리 판정·측정(증분)")
    s.add_argument("dir", type=Path)
    ir_dir(s)
    workers(s)
    s.set_defaults(func=cmd_evaluate)

    s = sub.add_parser("gate0", help="캐비넷 확인(Gate 0) 조정·1회 채점·확인 필요 결정")
    s.add_argument("action", choices=["calibrate", "score", "decide"])
    s.add_argument("profile_id", nargs="?")
    s.add_argument("--decision", choices=["pass", "cab"])
    s.add_argument("--rehearsal", type=Path, default=None, help="조정용 절반 리허설 기록 경로")
    ir_dir(s)
    s.set_defaults(func=cmd_gate0)

    s = sub.add_parser("qtech", help="기술 품질(Q_tech) 조정")
    s.add_argument("action", choices=["calibrate"])
    s.set_defaults(func=cmd_qtech)

    s = sub.add_parser("defects", help="결함 주입 회귀")
    s.add_argument("action", choices=["run"])
    s.add_argument("--half", choices=verify.HALVES, default="scoring")
    s.add_argument("--out", type=Path, default=None, help="기본 ROOT/defects")
    ir_dir(s)
    workers(s)
    s.set_defaults(func=cmd_defects)

    s = sub.add_parser("features", help="프로파일 특징(max_value=1.0) 출력")
    s.add_argument("profile_id")
    s.set_defaults(func=cmd_features)

    s = sub.add_parser("capture", help="프리셋에 넘길 캡처 정보: 파일·장비·NAM 로더 Output 값")
    s.add_argument("profile_id")
    s.set_defaults(func=cmd_capture)

    s = sub.add_parser(
        "upload", help="capture가 넘기는 캡처의 톤을 Anagram TONE3000 자리(USB, WSL)에 넣는다"
    )
    s.add_argument("profile_id")
    s.set_defaults(func=cmd_upload)

    s = sub.add_parser("archetype", help="아키타입 목록·추가·수정·골든·아키타입 특징")
    s.add_argument("action", choices=["list", "add", "edit", "golden", "ungolden", "signature"])
    s.add_argument("name", nargs="?")
    s.add_argument(
        "value",
        nargs="?",
        help="설명(add/edit), profile hash(golden/ungolden) 또는 아키타입 특징 JSON(signature): "
        '[{"label", "descriptor", "prefer": "high"|"low"}]',
    )
    s.set_defaults(func=cmd_archetype)

    s = sub.add_parser("tags", help="아키타입 태그(에이전트 판정)를 넣는다(--merge 없으면 통째로)")
    s.add_argument("action", choices=["import"])
    s.add_argument("file", type=Path, help="{profile_id: {label, tags: [{archetype, tier, why}]}}")
    s.add_argument("--merge", action="store_true", help="준 캡처만 바꾸고 나머지 태그는 둔다")
    s.set_defaults(func=cmd_tags)

    s = sub.add_parser("captures", help="의미 등급 판정 재료: 캡처별 이름·장비·소리·현재 태그")
    s.add_argument("--untagged", action="store_true", help="태그 파일에 아직 없는 캡처만")
    s.set_defaults(func=cmd_captures)

    s = sub.add_parser("recommend", help="아키타입 추천: 요구사항에 가까운 순서(등급 → 소리 점수)")
    s.add_argument("archetype")
    s.add_argument("--top", type=int, default=None, help="앞에서 N줄만(기본: 전부)")
    s.set_defaults(func=cmd_recommend)

    s = sub.add_parser("report", help="인수 조건 16행 실측 리포트(집계만)")
    s.add_argument("--out", dest="report_out", type=Path, required=True)
    s.add_argument("--defects-dir", dest="out", type=Path, default=None)
    s.set_defaults(func=cmd_report)

    s = sub.add_parser("label", help="gear_type 사용자 라벨")
    s.add_argument("profile_id")
    s.add_argument("label", choices=["amp", "amp_cab", "pedal"])
    s.set_defaults(func=cmd_label)

    s = sub.add_parser("set-reference-ir", help="청취 기준 IR(경로+sha256) 설정")
    s.add_argument("path", type=Path)
    s.set_defaults(func=cmd_set_reference_ir)

    s = sub.add_parser(
        "set-di", help="청취용 기본 DI 클립(48 kHz mono) 설정. <root>/di/*.wav는 화면에서 고른다"
    )
    s.add_argument("path", type=Path)
    s.set_defaults(func=cmd_set_di)

    s = sub.add_parser("prerender", help="화면의 재생 소리를 클립마다 미리 만든다(serve도 한다)")
    s.set_defaults(func=cmd_prerender)

    s = sub.add_parser("serve", help="로컬 화면(127.0.0.1)")
    s.add_argument("--port", type=int, default=web.PORT)
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("t3k", help="TONE3000(사용자 직접 실행, 승인 뒤에만 다운로드)")
    s.add_argument("action", choices=["login", "search", "approve", "download"])
    s.add_argument("--query", default="")
    s.add_argument("--gear", choices=["amp", "amp-cab"], default="amp")
    s.add_argument("--archetype", default="")
    s.add_argument("--candidates", type=Path, default=None, help="기본 ROOT/t3k/candidates.json")
    s.set_defaults(func=cmd_t3k)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        a.func(a, _store(a))
    except (ValueError, OSError, gate0.ScoringSetConsumed, t3k.T3kError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return EXIT_ERROR
    return 0


if __name__ == "__main__":
    sys.exit(main())
