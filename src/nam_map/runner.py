"""서브모델 로드·추론과 배치 평가(계획 3.1)."""

import multiprocessing
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import (
    FIRST_COMPLETED,
    BrokenExecutor,
    Future,
    ProcessPoolExecutor,
    wait,
)
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
import torch

# neural-amp-modeler는 0.13.0으로 고정한다(pyproject). `.nam` dict를 모델로 만드는 함수는
# `nam.models.init_from_nam`뿐인데 Linear·WaveNet·LSTM만 받는다 — A2(SlimmableContainer)는
# 서브모델마다 WaveNet dict를 따로 넘긴다(`load_submodel`). 이 우회와 출력은 0.13.0에서만
# 확인했다(로컬 428개 × 서브모델 2개 로드·추론). 버전을 올리면 그 확인부터 다시 한다.
from nam.models import init_from_nam

from nam_map.models import Admission, AdmissionStatus
from nam_map.nam_file import NamFile, read_nam
from nam_map.store import Store

DEFAULT_WORKERS = 12
HEARTBEAT_S = 60.0
WORKER_DIED = (
    "워커 비정상 종료(메모리 부족 등) — 같은 창의 파일 중 하나가 원인일 수 있다. "
    "다시 실행하면 재시도한다"
)
FILE_CHANGED = "판정 뒤 파일이 바뀌었다 — 다시 실행하면 새 내용을 판정·측정한다"
# 측정 단계 실패 사유의 접두사. 평가 기록(`inference_failures`)에 남기는 대상이다.
MEASURE_FAILURE_PREFIXES = ("추론 실패", "워커 비정상 종료", "저장 실패")

# 포함 판정을 받은 파일 하나를 측정한다: (스칼라, 배열).
# 워커에서 돌므로 pickle 가능한 최상위 함수(또는 그 partial)여야 한다.
Measure = Callable[[NamFile], tuple[dict[str, Any], dict[str, np.ndarray]]]


def load_submodel(model: dict[str, Any]) -> torch.nn.Module:
    """WaveNet `.nam` dict(서브모델 하나)를 eval 모드로 로드한다."""
    net = init_from_nam(model)
    net.eval()
    return net


def run(model: torch.nn.Module, x: np.ndarray) -> np.ndarray:
    """48 kHz float32 1-D 신호 전체를 한 번에 추론한다. 출력 길이 = 입력 길이."""
    if x.dtype != np.float32 or x.ndim != 1 or x.size == 0:
        raise ValueError(f"입력은 비어 있지 않은 1-D float32여야 한다: {x.dtype}, {x.shape}")
    with torch.no_grad():
        return model(torch.from_numpy(x)[None])[0].numpy().astype(np.float32, copy=False)


def run_stimuli(model: torch.nn.Module, stimuli: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    """자극마다 따로 추론한다(이어 붙이지 않음 — 메모리)."""
    return {name: run(model, x) for name, x in stimuli.items()}


@dataclass(frozen=True)
class BatchRecord:
    file: NamFile  # submodels는 비운다(메모리)
    admission: Admission  # 측정 중 예외가 나면 failed("추론 실패: …")
    cached: bool  # 같은 hash·측정 입력(엔진 버전·자극·기준 IR)의 결과가 있어 측정을 건너뜀


def _init_worker() -> None:
    torch.set_num_threads(1)


def _measure_one(measure: Measure, nf: NamFile):
    try:
        return measure(nf)
    except Exception as e:  # 한 파일의 실패가 배치를 멈추지 않게 사유로 바꾼다
        return f"추론 실패: {type(e).__name__}: {e}"


def evaluate_batch(
    paths: Sequence[Path],
    root: Path,
    store: Store,
    measure: Measure,
    labels: Mapping[str, str] | None = None,
    workers: int = DEFAULT_WORKERS,
    heartbeat_s: float = HEARTBEAT_S,
) -> list[BatchRecord]:
    """모든 파일을 판정하고, 포함된 파일 중 캐시가 없는 것만 프로세스 풀에서 측정해 저장한다.

    실패는 캐시하지 않는다(다음 실행에서 다시 시도). 결과는 `paths` 순서.
    가중치는 워커에 넘길 때 파일을 다시 읽어 얻는다 — 판정 뒤 내용이 바뀐 파일은 재지 않는다.
    """
    if workers < 1:
        raise ValueError(f"workers는 1 이상이어야 한다: {workers}")
    records: list[BatchRecord] = []
    todo: list[int] = []  # 인덱스만: 파일 수만큼 가중치를 들고 있지 않는다
    for i, path in enumerate(paths):
        nf = read_nam(path, root, labels)
        hit = nf.admission.status is AdmissionStatus.INCLUDED and store.has_result(nf.profile_id)
        records.append(BatchRecord(replace(nf, submodels=[]), nf.admission, hit))
        if nf.admission.status is AdmissionStatus.INCLUDED and not hit:
            todo.append(i)
    if not todo:
        return records

    start = time.monotonic()
    next_beat = start + heartbeat_s
    n_done = n_failed = 0

    def finish(i: int, out: Any) -> None:
        nonlocal n_done, n_failed
        n_done += 1
        if not isinstance(out, str):
            try:
                store.save_result(records[i].file.profile_id, *out)
            except OSError as e:  # 디스크 가득 참·권한 등: 그 파일만 실패, 배치는 잇는다
                out = f"저장 실패: {type(e).__name__}: {e}"
        if isinstance(out, str):
            n_failed += 1
            records[i] = replace(records[i], admission=Admission.failed(out))

    # fork는 부모가 이미 torch를 쓴 뒤라 멈출 수 있어 spawn을 쓴다
    ctx = multiprocessing.get_context("spawn")
    queue = deque(todo)
    while queue:
        broken = False
        n_workers = min(workers, len(queue))
        with ProcessPoolExecutor(n_workers, ctx, _init_worker) as pool:
            # 워커 수만큼만 제출한다: 워커가 죽으면 그 창만 의심 대상, 나머지는 새 풀에서 잇는다
            pending: dict[Future, int] = {}
            while (queue or pending) and not broken:
                while queue and len(pending) < n_workers:
                    i = queue.popleft()
                    nf = read_nam(paths[i], root, labels)
                    if nf.profile_id != records[i].file.profile_id:  # 내용 hash가 다르다
                        finish(i, FILE_CHANGED)
                        continue
                    try:
                        pending[pool.submit(_measure_one, measure, nf)] = i
                    except BrokenExecutor:  # 결과를 처리하는 사이 다른 워커가 죽었다
                        broken = True
                        if pending:
                            queue.appendleft(i)  # 이 파일은 죄가 없다 — 새 풀에서 다시
                        else:
                            finish(i, WORKER_DIED)  # 풀이 시작부터 깨졌다: 무한 반복 방지
                        break
                timeout = max(0.0, next_beat - time.monotonic())
                done, _ = wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
                for fut in done:
                    i = pending.pop(fut)
                    try:
                        out = fut.result()
                    except BrokenExecutor:
                        broken, out = True, WORKER_DIED
                    except Exception as e:  # 결과 pickle 실패 등: 그 파일만 실패
                        out = f"추론 실패: {type(e).__name__}: {e}"
                    finish(i, out)
                if time.monotonic() >= next_beat:
                    print(
                        f"[heartbeat] {time.monotonic() - start:.0f}s elapsed, "
                        f"측정 {n_done}/{len(todo)}, 실패 {n_failed}",
                        flush=True,
                    )
                    next_beat = time.monotonic() + heartbeat_s
            for i in pending.values():  # 깨진 풀의 같은 창
                finish(i, WORKER_DIED)
    return records
