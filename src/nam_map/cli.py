"""`nam-map` 진입점(계획 3.10). 출력은 JSON(집계·결과)이고, 오류는 stderr + 종료 코드.

종료 코드: 0 성공, 1 도메인 오류(입력·상태 부족 등), 2 argparse 사용 오류, 3 골든 지정 필요.
"""

import argparse
import json
import os
import sys
from collections import Counter
from functools import partial
from pathlib import Path

import numpy as np

from nam_map import (
    archetypes,
    dsp,
    features,
    gate0,
    pipeline,
    recommend,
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

EXIT_ERROR, EXIT_GOLDEN_REQUIRED = 1, 3
DEFAULT_REPORT = Path("reports/2026-11-28_phase1-measurement.md")
T3K_CLIENT_ENV = "T3K_CLIENT_ID"


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _store(a: argparse.Namespace) -> Store:
    return Store(root=a.root, state_dir=a.state_dir)


def _weights(a) -> np.ndarray:
    return dsp.reference_band_weights(pipeline.reference_irs(a.ir_dir))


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


# ---- 아키타입·추천·검증 ----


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
    _print(archetypes.get(store, a.name).model_dump(mode="json"))


def cmd_recommend(a, store: Store) -> None:
    out = recommend.recommend(store, a.archetype, _weights(a))
    for res in out["methods"].values():
        res["top5"] = [r.model_dump(mode="json") for r in res["top5"]]
        res["verification"] = res["verification"].model_dump(mode="json")
    _print(out)


def cmd_verify(a, store: Store) -> None:
    match a.action:
        case "hidden":
            _print(verify.hidden(store, _weights(a)))
        case "proxy":
            _print(verify.proxy(store, _weights(a)))
        case "blind-make":
            ts = verify.blind_make(store, a.method, a.seed, _weights(a))
            _print({"method": ts.method, "trials": len(ts.trials), "seed": ts.seed})
        case "blind-grade":
            g = verify.blind_grade(store, a.method, a.answers.split(","))
            _print(g.model_dump(mode="json"))
        case "spearman" if a.sample:
            _print({"sample_size": len(verify.qtech_sample(store, a.seed))})
        case "spearman":
            if not a.ranks:
                raise ValueError("spearman: --sample 또는 --ranks r1,r2,... 가 필요하다")
            _print({"rho": verify.qtech_spearman(store, [int(r) for r in a.ranks.split(",")])})


def cmd_report(a, store: Store) -> None:
    md = report.write(store, _weights(a), _defects_dir(a, store), a.report_out)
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


def cmd_serve(a, store: Store) -> None:
    server = web.make_server(store, _weights(a), a.port)
    print(f"http://{web.HOST}:{server.server_address[1]}/", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def cmd_t3k(a, store: Store) -> None:
    import httpx  # 실제 네트워크는 사용자가 직접 돌리는 이 명령에서만 쓴다

    approvals = store.state_dir / "approvals.json"
    if a.action == "approve":
        _print(t3k.approve(a.candidates, approvals).model_dump(mode="json"))
        return
    client_id = os.environ.get(T3K_CLIENT_ENV)
    if not client_id:
        raise ValueError(f"TONE3000 client_id가 없다 — 환경 변수 {T3K_CLIENT_ENV}를 설정할 것")
    with httpx.Client(timeout=60) as http:
        match a.action:
            case "login":
                t3k.login(http, client_id)
                _print({"token": str(t3k.DEFAULT_TOKEN_PATH)})
            case "search":
                client = t3k.T3kClient(http, client_id)
                ids = t3k.search(client, a.query, a.gear)
                c = t3k.make_candidates(a.archetype, ids, "search")
                a.candidates.parent.mkdir(parents=True, exist_ok=True)
                a.candidates.write_text(c.model_dump_json(indent=2))
                _print(c.model_dump(mode="json"))
            case "download":
                client = t3k.T3kClient(http, client_id)
                res = t3k.download(client, a.candidates, approvals)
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

    s = sub.add_parser("gate0", help="Gate 0 조정·1회 채점·확인 필요 결정")
    s.add_argument("action", choices=["calibrate", "score", "decide"])
    s.add_argument("profile_id", nargs="?")
    s.add_argument("--decision", choices=["pass", "cab"])
    s.add_argument("--rehearsal", type=Path, default=None, help="조정용 절반 리허설 기록 경로")
    ir_dir(s)
    s.set_defaults(func=cmd_gate0)

    s = sub.add_parser("qtech", help="Q_tech 시그모이드 조정")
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

    s = sub.add_parser("archetype", help="아키타입 목록·추가·수정·골든")
    s.add_argument("action", choices=["list", "add", "edit", "golden", "ungolden"])
    s.add_argument("name", nargs="?")
    s.add_argument("value", nargs="?", help="설명(add/edit) 또는 profile hash(golden/ungolden)")
    s.set_defaults(func=cmd_archetype)

    s = sub.add_parser("recommend", help="아키타입 추천 상위 5(방식별)")
    s.add_argument("archetype")
    ir_dir(s)
    s.set_defaults(func=cmd_recommend)

    s = sub.add_parser("verify", help="숨긴 골든·대리·블라인드·Spearman")
    s.add_argument("action", choices=["hidden", "proxy", "blind-make", "blind-grade", "spearman"])
    s.add_argument("--method", choices=recommend.METHODS, default="baseline")
    s.add_argument("--seed", type=int, default=20261128)
    s.add_argument("--answers", default="", help="blind-grade: 고른 hash 10개(쉼표)")
    s.add_argument("--sample", action="store_true", help="spearman: 청취 표본 15개 생성")
    s.add_argument("--ranks", default="", help="spearman: 표본 순서대로 사용자 순위(쉼표)")
    ir_dir(s)
    s.set_defaults(func=cmd_verify)

    s = sub.add_parser("report", help="인수 조건 16행 실측 리포트(집계만)")
    s.add_argument("--out", dest="report_out", type=Path, default=DEFAULT_REPORT)
    s.add_argument("--defects-dir", dest="out", type=Path, default=None)
    ir_dir(s)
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

    s = sub.add_parser("serve", help="로컬 화면(127.0.0.1)")
    s.add_argument("--port", type=int, default=8765)
    ir_dir(s)
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("t3k", help="TONE3000(사용자 직접 실행, 승인 뒤에만 다운로드)")
    s.add_argument("action", choices=["login", "search", "approve", "download"])
    s.add_argument("--query", default="")
    s.add_argument("--gear", choices=["amp", "amp-cab"], default="amp")
    s.add_argument("--archetype", default="")
    s.add_argument("--candidates", type=Path, default=Path("local/t3k/candidates.json"))
    s.set_defaults(func=cmd_t3k)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        a.func(a, _store(a))
    except recommend.GoldenRequired as e:
        print(f"{e} — `nam-map archetype golden <아키타입> <hash>`로 지정할 것", file=sys.stderr)
        return EXIT_GOLDEN_REQUIRED
    except (ValueError, OSError, gate0.ScoringSetConsumed, t3k.T3kError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return EXIT_ERROR
    return 0


if __name__ == "__main__":
    sys.exit(main())
