"""로컬 파일 저장소(계획 3.1). 원시 측정값만 캐시한다 — 판정·점수는 저장하지 않는다."""

import json
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

# 측정 코드가 바뀌면 올린다. 저장된 결과의 버전이 다르면 다시 측정한다.
ENGINE_VERSION = "1"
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


def _check_pid(profile_id: str) -> None:
    if not _SHA256.match(profile_id):
        raise ValueError(f"profile_id는 소문자 sha256 hex여야 한다: {profile_id!r}")


@dataclass(frozen=True)
class Store:
    root: Path = Path("local")
    # None도 받는다(cli --state-dir 기본값). __post_init__이 root/state로 채워 생성 뒤엔 늘 Path
    # M7 스모크는 local/smoke/state/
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

    # 원시 측정값: results/<sha256>.npz(배열) 먼저, .json(스칼라 + 엔진 버전)을 마지막에 쓴다.
    # .json이 커밋 표시다.
    def has_result(self, profile_id: str) -> bool:
        _check_pid(profile_id)
        meta = _read_json(self.results_dir / f"{profile_id}.json")
        return meta is not None and meta["engine_version"] == ENGINE_VERSION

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
            {"engine_version": ENGINE_VERSION, "scalars": scalars},
        )

    def load_scalars(self, profile_id: str) -> dict[str, Any]:
        """스칼라만 읽는다 — 프로파일당 ~1 MB인 배열(npz)은 열지 않는다."""
        _check_pid(profile_id)
        json_path = self.results_dir / f"{profile_id}.json"
        meta = _read_json(json_path)
        if meta is None:
            raise FileNotFoundError(json_path)
        if meta["engine_version"] != ENGINE_VERSION:
            raise ValueError(
                f"엔진 버전 불일치: 저장 {meta['engine_version']} ≠ 현재 {ENGINE_VERSION}"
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
