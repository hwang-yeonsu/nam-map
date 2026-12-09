"""결함 고정 세트(`local/defects/normal_set.json`의 캡처)를 지금 엔진으로 다시 잰다.

`nam-map defects run`은 정상 세트를 지금 규칙으로 다시 골라, 라이브러리가 늘면 고정 기록과 달라
멈춘다(#47). 이 스크립트는 고정 목록을 그대로 다시 잰다. 결과가 이미 지금 입력과 맞으면 건너뛴다.
엔진 버전을 올리거나 측정 IR을 바꾼 뒤 `docs/runbook.md` 순서대로 부른다.
실행(저장소 루트): uv run python scripts/remeasure_defects.py
"""

import json
from functools import partial
from pathlib import Path

from nam_map import pipeline, runner, verify
from nam_map.models import AdmissionStatus
from nam_map.store import Store


def remeasure(
    store: Store, out: Path, measure_fn: runner.Measure, workers: int = runner.DEFAULT_WORKERS
) -> list[runner.BatchRecord]:
    """`out`에 고정된 정상 세트를 다시 골라 쓰지 않고 그대로 잰다(`out/results`, 증분)."""
    ids = json.loads((out / verify.NORMAL_SET).read_text(encoding="utf-8"))["profile_ids"]
    by_id = {p.profile_id: p.path for p in pipeline.list_profiles(store)}
    if missing := [pid for pid in ids if pid not in by_id]:
        raise ValueError(
            f"고정 세트 캡처가 라이브러리에 없다(되돌려 놓거나 사용자에게 묻는다): {missing}"
        )
    records = runner.evaluate_batch(
        [by_id[pid] for pid in ids],
        pipeline.library_dir(store),
        Store(root=out),
        measure_fn,
        store.read_state("labels") or {},
        workers,
    )
    excluded = AdmissionStatus.EXCLUDED
    if left := [r.file.profile_id for r in records if r.admission.status is excluded]:
        raise ValueError(
            f"고정 세트 캡처가 측정 대상에서 빠졌다(라벨 등 — 사용자에게 묻는다): {left}"
        )
    return records


def main() -> None:
    store = Store(root=Path("local"))
    irs = tuple(pipeline.reference_irs(pipeline.DEFAULT_IR_DIR))
    records = remeasure(store, Path("local/defects"), partial(verify.measure_defects, irs))
    failed = [r.file.profile_id for r in records if r.admission.status is AdmissionStatus.FAILED]
    print(f"{len(records)}개 · 캐시 {sum(r.cached for r in records)} · 실패 {failed}", flush=True)


if __name__ == "__main__":  # spawn 워커가 이 파일을 다시 읽을 때 측정을 또 시작하지 않게
    main()
