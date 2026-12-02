"""`.nam` 파싱·입력 판정(계획 3.2). 내용 문제는 예외 대신 `Admission`으로 돌려준다."""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeGuard, cast, get_args

from nam_map.models import Admission, IncludedLabel, UserLabel

A2_ARCHITECTURE = "SlimmableContainer"
SAMPLE_RATE = 48000
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class NamFile:
    path: Path
    profile_id: str  # 파일 바이트 sha256
    admission: Admission
    group_key: str | None = None
    group_key_is_fallback: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    # A2 구조가 유효하면 gear_type과 무관하게 채운다: [(max_value, WaveNet .nam dict)]
    submodels: list[tuple[float, dict[str, Any]]] = field(default_factory=list)


def validate_labels(labels: Mapping[str, str]) -> None:
    allowed = get_args(UserLabel)
    for key, value in labels.items():
        if not _SHA256.match(key) or value not in allowed:
            raise ValueError(f"labels 항목 오류: {key!r} → {value!r} (허용 라벨: {allowed})")


def _is_number(x: object) -> TypeGuard[int | float]:
    return isinstance(x, int | float) and not isinstance(x, bool)


def _group_key(path: Path, root: Path, metadata: dict[str, Any]) -> tuple[str | None, bool]:
    if path.parent.resolve() != root.resolve():
        return path.parent.name, False
    make, model = metadata.get("gear_make"), metadata.get("gear_model")
    if make and model:
        return f"{make}+{model}", True
    return None, True


def read_nam(path: Path, root: Path, labels: Mapping[str, str] | None = None) -> NamFile:
    """`path`를 읽어 판정한다. `root`는 스캔 루트(그룹 키 결정용), `labels`는 hash → 사용자 라벨."""
    labels = labels or {}
    validate_labels(labels)
    try:
        raw = path.read_bytes()
    except OSError as e:  # 권한 없음·디렉터리: 내용 해시를 못 구하니 경로 해시를 ID로 쓴다
        pid = hashlib.sha256(str(path).encode()).hexdigest()
        return NamFile(path, pid, Admission.failed(f"읽기 실패: {type(e).__name__}: {e}"))
    pid = hashlib.sha256(raw).hexdigest()

    def failed(reason: str) -> NamFile:
        return NamFile(path, pid, Admission.failed(reason))

    if not raw.strip():
        return failed("빈 파일")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as e:  # 깨진 JSON·인코딩, 거대 정수, 깊은 중첩
        return failed(f"JSON 파싱 실패: {e}")
    if not isinstance(data, dict):
        return failed("최상위가 JSON 객체가 아님")
    if "architecture" not in data:
        return failed("키 누락: architecture")
    if data["architecture"] != A2_ARCHITECTURE:
        return NamFile(path, pid, Admission.excluded(f"A2 아님: {data['architecture']}"))
    if "sample_rate" not in data:
        return failed("키 누락: sample_rate")
    sr = data["sample_rate"]
    if not _is_number(sr):
        return failed(f"sample_rate 형식 오류: {sr!r}")
    if sr != SAMPLE_RATE:
        return NamFile(path, pid, Admission.excluded(f"sample_rate={sr}"))
    config = data.get("config")
    if not isinstance(config, dict) or "submodels" not in config:
        return failed("키 누락: config.submodels")
    if not isinstance(config["submodels"], list):
        return failed("submodels 형식 오류: 목록 아님")
    if not config["submodels"]:
        return failed("submodels 비어 있음")
    submodels = []
    for i, sub in enumerate(config["submodels"]):
        mv = sub.get("max_value") if isinstance(sub, dict) else None
        model = sub.get("model") if isinstance(sub, dict) else None
        if not (_is_number(mv) and 0 < mv <= 1 and isinstance(model, dict)):
            return failed(f"submodels[{i}] 형식 오류: max_value·model 필요")
        submodels.append((mv, model))
    metadata = data.get("metadata", {})
    if not isinstance(metadata, dict):
        return failed("metadata 형식 오류")

    group_key, fallback = _group_key(path, root, metadata)

    def done(admission: Admission) -> NamFile:
        return NamFile(path, pid, admission, group_key, fallback, metadata, submodels)

    # 사용자 라벨(labels.json)은 gear_type보다 우선한다. Gate 0 확인 결정은 여기가 아니라
    # listening state의 gate0_decision 기록으로 들어온다(pipeline.gate0_decisions)
    if pid in labels:
        label, reason = labels[pid], f"사용자 라벨={labels[pid]}"
    elif "gear_type" in metadata:
        label, reason = metadata["gear_type"], f"gear_type={metadata['gear_type']}"
    else:
        return done(Admission.excluded("gear_type 없음 — 라벨 지정 필요"))
    if label not in ("amp", "amp_cab"):
        return done(Admission.excluded(reason))
    if group_key is None:
        return done(Admission.excluded("그룹 키 없음: tone_id·gear_make·gear_model 없음"))
    return done(Admission.included(cast(IncludedLabel, label)))
