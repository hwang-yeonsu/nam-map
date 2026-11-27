"""`nam-map` 진입점(계획 3.10). 출력은 JSON(집계·결과)이고, 오류는 stderr + 종료 코드.

종료 코드: 0 성공, 1 도메인 오류(입력·상태 부족 등), 2 argparse 사용 오류, 3 골든 지정 필요.
"""

import argparse
import json
import sys
from collections import Counter
from functools import partial
from pathlib import Path

from nam_map import gate0, pipeline, runner, verify
from nam_map.models import AdmissionStatus
from nam_map.store import Store

EXIT_ERROR, EXIT_GOLDEN_REQUIRED = 1, 3
DEFAULT_DEFECTS_DIR = Path("local/defects")


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _store(a: argparse.Namespace) -> Store:
    return Store(root=a.root, state_dir=a.state_dir)


# ---- M3: 평가·조정·채점·결함 ----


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
    if a.action == "calibrate":
        real, excluded = pipeline.cab_irs(a.ir_dir)
        cal = pipeline.calibrate_gate0(store, real, gate0.synth_cab_responses(), excluded)
        _print(store.read_calibration("gate0") | {"n_negative": cal.n_negative})
    elif a.rehearsal:
        real, _ = pipeline.cab_irs(a.ir_dir)
        _print(verify.score_gate0(store, rehearsal_dir=a.rehearsal, real_irs=real))
    else:
        _print(verify.score_gate0(store))


def cmd_qtech(a, store: Store) -> None:
    pipeline.calibrate_qtech(store)
    _print(store.read_calibration("qtech_meta"))


def cmd_defects(a, store: Store) -> None:
    irs = tuple(pipeline.reference_irs(a.ir_dir))
    measure_fn = partial(verify.measure_defects, irs)
    _print(verify.run_defects(store, a.half, a.out, measure_fn, a.workers))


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

    s = sub.add_parser("gate0", help="Gate 0 조정·1회 채점")
    s.add_argument("action", choices=["calibrate", "score"])
    s.add_argument("--rehearsal", type=Path, default=None, help="조정용 절반 리허설 기록 경로")
    ir_dir(s)
    s.set_defaults(func=cmd_gate0)

    s = sub.add_parser("qtech", help="Q_tech 시그모이드 조정")
    s.add_argument("action", choices=["calibrate"])
    s.set_defaults(func=cmd_qtech)

    s = sub.add_parser("defects", help="결함 주입 회귀")
    s.add_argument("action", choices=["run"])
    s.add_argument("--half", choices=verify.HALVES, default="scoring")
    s.add_argument("--out", type=Path, default=DEFAULT_DEFECTS_DIR)
    ir_dir(s)
    workers(s)
    s.set_defaults(func=cmd_defects)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        a.func(a, _store(a))
    except (ValueError, FileNotFoundError, gate0.ScoringSetConsumed) as e:
        print(f"오류: {e}", file=sys.stderr)
        return EXIT_ERROR
    return 0


if __name__ == "__main__":
    sys.exit(main())
