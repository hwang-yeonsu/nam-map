"""청취 기록(계획 3.7, U8): 재생·결정마다 그때의 기준 IR sha256을 state에 남긴다."""

import re
from collections.abc import Mapping
from typing import Any

from nam_map.store import STATE_LOCK, Store

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def append_listening(store: Store, kind: str, record: Mapping[str, Any]) -> None:
    """state `listening.json`(목록)에 `{"kind": kind, **record}`를 덧붙인다. ir_sha256 필수."""
    sha = record.get("ir_sha256")
    if not (isinstance(sha, str) and _SHA256.match(sha)):
        raise ValueError(f"listening 기록에는 유효한 ir_sha256이 필요하다: {sha!r}")
    if not kind:
        raise ValueError("kind가 비어 있다")
    with STATE_LOCK:
        store.write_state(
            "listening", [*(store.read_state("listening") or []), {"kind": kind, **record}]
        )
