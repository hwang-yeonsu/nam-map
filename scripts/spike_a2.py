"""가정 1 재확인(계획 M0-3): 로컬 A2 파일 × 서브모델 전부 로드하고 1초 잡음을 추론한다.

출력은 집계만(파일·모델 ID 없음). 사용법: uv run python scripts/spike_a2.py [--root DIR] [--limit N]
"""

import argparse
import time
from collections import Counter
from pathlib import Path

import numpy as np
import torch

from nam_map.nam_file import SAMPLE_RATE, read_nam
from nam_map.runner import load_submodel, run

HEARTBEAT_S = 60.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path("local/t3k/neural-models-t3k"))
    ap.add_argument("--limit", type=int, default=None, help="앞에서 N개 파일만")
    args = ap.parse_args()

    paths = sorted(args.root.rglob("*.nam"))[: args.limit]
    if not paths:
        raise SystemExit(f".nam 파일 없음: {args.root}")
    torch.set_num_threads(1)  # 배치 워커와 같은 조건
    x = (0.1 * np.random.default_rng(0).standard_normal(SAMPLE_RATE)).astype(np.float32)

    gear_types: Counter[str] = Counter()
    failures: Counter[str] = Counter()
    max_values: Counter[float] = Counter()
    receptive_fields: Counter[int] = Counter()
    rtf: list[float] = []
    n_sub = n_ok = 0
    start = last_beat = time.monotonic()
    for k, path in enumerate(paths, 1):
        nf = read_nam(path, root=args.root)
        gear_types[str(nf.metadata.get("gear_type"))] += 1
        if not nf.submodels:
            failures[f"A2 구조 아님: {nf.admission.reason}"] += 1
        for mv, model in nf.submodels:
            n_sub += 1
            max_values[mv] += 1
            try:
                net = load_submodel(model)
                t0 = time.perf_counter()
                y = run(net, x)
                elapsed = time.perf_counter() - t0
            except Exception as e:
                failures[f"{type(e).__name__}"] += 1
                continue
            if y.shape != x.shape:
                failures["길이 불일치"] += 1
            elif not np.isfinite(y).all():
                failures["비유한값"] += 1
            else:
                n_ok += 1
                rtf.append(elapsed / (len(x) / SAMPLE_RATE))
                receptive_fields[int(net.receptive_field)] += 1
        if time.monotonic() - last_beat >= HEARTBEAT_S or k == len(paths):
            last_beat = time.monotonic()
            print(
                f"[heartbeat] {last_beat - start:.0f}s elapsed, 파일 {k}/{len(paths)}, "
                f"서브모델 성공 {n_ok}/{n_sub}",
                flush=True,
            )

    print(f"파일 {len(paths)}개, gear_type {dict(gear_types)}")
    print(f"서브모델 {n_sub}개(max_value {dict(max_values)}): 성공 {n_ok}, 실패 {n_sub - n_ok}")
    print(f"실패 사유 {dict(failures)}")
    if rtf:
        q50, q90 = np.percentile(rtf, [50, 90])
        print(
            f"실시간 배율(처리/오디오, 1스레드) 중앙값 {q50:.3f}, "
            f"p90 {q90:.3f}, 최대 {max(rtf):.3f}"
        )
    print(f"수용장(샘플) {dict(receptive_fields)}")


if __name__ == "__main__":
    main()
