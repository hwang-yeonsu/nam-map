"""로컬 파일 저장소. 원시 측정값만 캐시한다 — 판정·점수는 저장하지 않는다."""

import hashlib
import json
import os
import re
import tempfile
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np

from nam_map import stimuli as st

# 측정 코드가 바뀌면 올린다(tests/test_store.py가 측정 출력을 고정값으로 묶어 둔다).
# 자극·기준 IR은 내용 지문으로 따로 비교한다. 결과를 만든 입력 하나라도 지금과 다르면 다시 측정한다.
ENGINE_VERSION = "2"  # 2: 입력 기준이 적힌 캡처의 feature을 12 dBu에 맞춰 잰다
# 기준 IR 지문: evaluate가 측정 전에 config에 적고, 결과 메타에 같은 이름으로 남는다
REFERENCE_IRS = "reference_irs_sha256"
_INPUT_NAMES = {"engine_version": "엔진 버전", "stimuli_sha256": "자극", REFERENCE_IRS: "기준 IR"}
STATE_NAMES = frozenset(
    {
        "config",
        "archetypes",
        "labels",
        "approvals",
        "listening",
        "consumed",
        "tags",
    }
)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
# 상태 파일 읽기-수정-쓰기를 한 프로세스의 스레드끼리 직렬화한다(ThreadingHTTPServer).
# shortcut: 프로세스 사이(CLI와 서버 동시 실행)는 막지 못한다, 필요해지면 파일 잠금으로 바꾼다.
STATE_LOCK = threading.RLock()
_CALIBRATION_NAME = re.compile(r"^[a-z0-9_]+$")


def _atomic_write(path: Path, write) -> None:
    """같은 디렉터리의 임시 파일에 쓰고 디스크에 내린(fsync) 뒤 `os.replace`로 바꾼다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            write(f)
            f.flush()
            os.fsync(f.fileno())  # 정전 뒤에 바뀐 이름이 빈 파일을 가리키지 않게
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """중간에 끊겨도 이전 내용이 남는다. 새 파일은 0600(mkstemp)으로 생긴다."""
    _atomic_write(path, lambda f: f.write(data))


def write_json_atomic(path: Path, data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2).encode()  # 직렬화 실패는 쓰기 전에 난다
    write_bytes_atomic(path, text)


def _read_json(path: Path) -> Any | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


@cache
def stimuli_sha256() -> str:
    """측정 자극 전체(이름·분석 구간·신호 바이트)의 지문.

    프로세스당 한 번 계산한다 — 요청마다 결과 수백 개와 비교한다."""
    h = hashlib.sha256()
    for s in st.build_stimuli().values():
        h.update(repr((s.name, s.segments, s.notes, s.f0_hz)).encode())
        h.update(s.signal.tobytes())
    return h.hexdigest()


def irs_sha256(irs: Sequence[np.ndarray]) -> str:
    """기준 IR 배열(측정에 넘기는 그대로)의 지문."""
    h = hashlib.sha256()
    for a in irs:
        h.update(f"{a.dtype.str}{a.shape}".encode())
        h.update(np.ascontiguousarray(a).tobytes())
    return h.hexdigest()


def _check_pid(profile_id: str) -> None:
    if not _SHA256.match(profile_id):
        raise ValueError(f"profile_id는 소문자 sha256 hex여야 한다: {profile_id!r}")


@dataclass(frozen=True)
class Store:
    root: Path = Path("local")
    # None도 받는다(cli --state-dir 기본값). __post_init__이 root/state로 채워 생성 뒤엔 늘 Path
    # 전 명령 스모크 실행은 local/smoke/state/
    state_dir: Path = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.state_dir is None:
            object.__setattr__(self, "state_dir", self.root / "state")

    @property
    def results_dir(self) -> Path:
        return self.root / "results"

    @property
    def calibration_dir(self) -> Path:
        return self.root / "calibration"

    def result_inputs(self) -> dict[str, str | None]:
        """결과가 맞아야 할 측정 입력. 엔진 버전·자극은 지금 코드, 기준 IR은 마지막 evaluate가
        config에 적은 지문이다(없으면 None).

        shortcut: 결함 저장소(`defects run`의 출력 폴더)는 config가 없어 늘 None이라, 기준 IR을
        바꿔도 옛 결함 결과를 캐시로 쓴다. 측정에 쓴 IR의 지문을 호출자가 넘기면 고쳐진다.
        """
        return {
            "engine_version": ENGINE_VERSION,
            "stimuli_sha256": stimuli_sha256(),
            REFERENCE_IRS: (self.read_state("config") or {}).get(REFERENCE_IRS),
        }

    def _stale_inputs(self, meta: dict[str, Any]) -> list[str]:
        """저장 때와 지금이 다른 입력의 이름. 필드가 없는 옛 결과는 다르다고 본다(fail closed)."""
        now = self.result_inputs()
        return [_INPUT_NAMES[k] for k, v in now.items() if k not in meta or meta[k] != v]

    # 원시 측정값: results/<sha256>.npz(배열) 먼저, .json(스칼라 + 측정 입력)을 마지막에 쓴다.
    # .json이 커밋 표시다.
    def has_result(self, profile_id: str) -> bool:
        _check_pid(profile_id)
        meta = _read_json(self.results_dir / f"{profile_id}.json")
        return meta is not None and not self._stale_inputs(meta)

    def save_result(
        self, profile_id: str, scalars: dict[str, Any], arrays: dict[str, np.ndarray]
    ) -> None:
        _check_pid(profile_id)
        # numpy stub은 **kwds에 allow_pickle(bool) 키가 섞일 수 있다고 본다
        _atomic_write(
            self.results_dir / f"{profile_id}.npz",
            lambda f: np.savez(f, **arrays),  # type: ignore[arg-type]
        )
        write_json_atomic(
            self.results_dir / f"{profile_id}.json",
            {**self.result_inputs(), "scalars": scalars},
        )

    def load_scalars(self, profile_id: str) -> dict[str, Any]:
        """스칼라만 읽는다 — 프로파일당 ~1 MB인 배열(npz)은 열지 않는다."""
        _check_pid(profile_id)
        json_path = self.results_dir / f"{profile_id}.json"
        meta = _read_json(json_path)
        if meta is None:
            raise FileNotFoundError(json_path)
        if stale := self._stale_inputs(meta):
            raise ValueError(
                f"측정 입력이 저장 때와 다르다({', '.join(stale)}) — 다시 측정해야 한다"
            )
        return meta["scalars"]

    def load_result(self, profile_id: str) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
        scalars = self.load_scalars(profile_id)
        with np.load(self.results_dir / f"{profile_id}.npz") as z:
            arrays = {k: z[k] for k in z.files}
        return scalars, arrays

    def _state_path(self, name: str) -> Path:
        if name not in STATE_NAMES:
            raise ValueError(f"알 수 없는 state 이름: {name!r} (허용: {sorted(STATE_NAMES)})")
        return self.state_dir / f"{name}.json"

    def read_state(self, name: str) -> Any | None:
        """파일이 없으면 None."""
        return _read_json(self._state_path(name))

    def write_state(self, name: str, data: Any) -> None:
        write_json_atomic(self._state_path(name), data)

    def _calibration_path(self, name: str) -> Path:
        if not _CALIBRATION_NAME.match(name):
            raise ValueError(f"calibration 이름 형식 오류: {name!r}")
        return self.calibration_dir / f"{name}.json"

    def read_calibration(self, name: str) -> Any | None:
        """파일이 없으면 None."""
        return _read_json(self._calibration_path(name))

    def write_calibration(self, name: str, data: Any) -> None:
        write_json_atomic(self._calibration_path(name), data)
