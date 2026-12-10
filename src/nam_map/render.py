"""청취 렌더: DI(입력 맞춤) → 서브모델 → 기준 IR 컨볼루션 → TARGET_LUFS 맞춤.

캡처 파일에 입력 기준(`input_level_dbu`)이 있으면 DI를 feature을 잴 때와 같은 이득
(`measure.input_delta_db`, 12 dBu 기준)으로 넣는다. 화면에서 듣는 소리가 잰 소리와 같은 세기로
친 소리다. 기준 IR·기본 DI는 `config` state에 경로와 sha256으로 저장한다. 없거나 파일이 바뀌었으면
에러다(어떤 IR로도 대신하지 않는다). 청취용 DI는 기본 클립과 `<store.root>/di/*.wav` 중에서 파일
이름(확장자 뺀 것)으로 고른다. 렌더 결과는 `<store.root>/render/<cache_key>.wav`에 두고,
캐시 키 = sha256(RENDER_VERSION, profile hash, max_value, DI sha256, IR sha256)이다.
추가 IR(`extra_ir`)을 주면 그 sha256이 키 끝에 붙는다(없을 때 메타에는 그 칸이 없다).
렌더 계산을 바꾸면 RENDER_VERSION을 올린다 — 키가 달라져 다시 만든다. 옛 파일은 지우지 않는다.
"""

import hashlib
import io
import json
from math import gcd, isfinite, log10
from pathlib import Path

import numpy as np
import pyloudnorm as pyln
import soundfile as sf
from pydantic import BaseModel, ConfigDict
from scipy.signal import fftconvolve, resample_poly

from nam_map import measure, runner
from nam_map.models import MaxValue, Sha256
from nam_map.nam_file import read_nam
from nam_map.store import Store, write_bytes_atomic, write_json_atomic

SAMPLE_RATE = 48000
# 렌더 계산이 바뀌면 올린다(캐시 키 맨 앞). 1 = 키에 버전이 없던 2026-12-09까지의 렌더
RENDER_VERSION = 2
# 재생 라우드니스. 12-09 라이브러리 재생 소리 3,105개(입력 맞춤 뒤)의 피크 − 라우드니스
# 최대 24.1 dB가 0 dBFS 아래에 들게 −18에서 낮췄다. 그래도 넘치는 새 캡처는 피크 축소가 따로 낮춘다
TARGET_LUFS = -25.0
RENDER_DIR = "render"
DI_DIR = "di"
_IR_KEY = "reference_ir"
_DI_KEY = "di"


class RenderRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    profile_id: Sha256
    max_value: MaxValue
    di_sha256: Sha256
    ir_sha256: Sha256
    extra_ir_sha256: Sha256 | None = None  # 기준 IR 앞에 한 번 더 건 IR(없으면 None)
    cache_key: Sha256
    path: Path
    loudness_lufs: float  # 최종 WAV의 통합 라우드니스
    # 피크가 0 dBFS를 넘어 전체를 줄인 양. 0이 아니면 TARGET_LUFS 맞춤이 그만큼 깨진 것이다
    peak_reduction_db: float


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_mono(path: Path, what: str) -> tuple[np.ndarray, int]:
    try:
        data, sr = sf.read(path, dtype="float64", always_2d=True)
    except sf.LibsndfileError as e:
        raise ValueError(f"{what}를 오디오로 읽을 수 없다: {path} ({e})") from e
    if data.shape[1] != 1:
        raise ValueError(f"{what}는 mono여야 한다: 채널 {data.shape[1]}개 ({path})")
    if data.shape[0] == 0:
        raise ValueError(f"{what} 파일이 비어 있다: {path}")
    if not np.isfinite(data).all():
        raise ValueError(f"{what}에 유한하지 않은 샘플이 있다: {path}")
    if not data.any():
        raise ValueError(f"{what}가 무음이다: {path}")
    return data[:, 0], sr


def _read_ir(path: Path, what: str) -> np.ndarray:
    """mono IR을 읽어 48 kHz로 맞춘다."""
    ir, sr = _read_mono(path, what)
    if sr != SAMPLE_RATE:
        g = gcd(SAMPLE_RATE, sr)
        ir = resample_poly(ir, SAMPLE_RATE // g, sr // g)
    return ir


def _set_input(store: Store, key: str, path: Path, what: str) -> None:
    path = Path(path).resolve()
    sha = _sha256(path)  # 없는 파일은 여기서 FileNotFoundError
    _, sr = _read_mono(path, what)
    if key == _DI_KEY and sr != SAMPLE_RATE:
        raise ValueError(f"DI는 {SAMPLE_RATE} Hz여야 한다: {sr} Hz ({path})")
    config = store.read_state("config") or {}
    config[key] = {"path": str(path), "sha256": sha}
    store.write_state("config", config)


def set_reference_ir(store: Store, path: Path) -> None:
    """기준 IR(mono, 샘플레이트 무관 — 렌더 때 48 kHz로 리샘플)을 설정한다."""
    _set_input(store, _IR_KEY, path, "기준 IR")


def set_di(store: Store, path: Path) -> None:
    """청취용 기본 DI 클립(48 kHz mono 실제 기타 DI)을 정한다. 이름이 `<root>/di/`와 겹치면 에러."""
    clash = store.root / DI_DIR / f"{Path(path).stem}.wav"
    if clash.is_file() and clash.resolve() != Path(path).resolve():
        raise ValueError(f"DI 클립 이름이 겹친다: {clash.stem} ({clash}, {Path(path).resolve()})")
    _set_input(store, _DI_KEY, path, "DI")


def _configured(store: Store, key: str, missing: str) -> tuple[Path, str]:
    entry = (store.read_state("config") or {}).get(key)
    if entry is None:
        raise ValueError(missing)
    path, sha = Path(entry["path"]), entry["sha256"]
    if _sha256(path) != sha:
        raise ValueError(f"설정 후 파일이 바뀌었다(sha256 불일치): {path} — 다시 설정할 것")
    return path, sha


def reference_ir(store: Store) -> tuple[Path, str]:
    """설정된 기준 IR (경로, sha256). 미설정·변경은 에러."""
    return _configured(
        store, _IR_KEY, "기준 IR 미설정 — `nam-map set-reference-ir <path>`로 먼저 지정할 것"
    )


def default_di_name(store: Store) -> str | None:
    """`set-di`로 정한 기본 클립의 이름(파일 이름에서 확장자를 뺀 것). 미설정이면 None."""
    entry = (store.read_state("config") or {}).get(_DI_KEY)
    return None if entry is None else Path(entry["path"]).stem


def di_clips(store: Store) -> dict[str, Path]:
    """고를 수 있는 청취용 DI 클립: 이름 → 경로. 기본 클립 다음에 `<root>/di/*.wav`를 이름순으로."""
    entry = (store.read_state("config") or {}).get(_DI_KEY)
    paths = [] if entry is None else [Path(entry["path"])]
    paths += sorted(p for p in (store.root / DI_DIR).glob("*.wav") if p.is_file())
    clips: dict[str, Path] = {}
    for path in paths:
        seen = clips.setdefault(path.stem, path)  # 이름은 링크 이름, 같은 파일인지는 실제 경로로
        if seen.resolve() != path.resolve():
            raise ValueError(f"DI 클립 이름이 겹친다: {path.stem} ({seen}, {path})")
    return clips


def di_clip(store: Store, name: str | None = None) -> tuple[Path, str]:
    """청취용 DI (경로, sha256). `name`이 없으면 기본 클립. 미설정·변경·없는·겹치는 이름은 에러."""
    clips = di_clips(store)  # 이름이 겹치면 기본 클립을 쓸 때도 여기서 에러
    if name is None or name == default_di_name(store):
        return _configured(
            store, _DI_KEY, "청취용 DI 미설정 — `local/di/`의 48 kHz mono 클립을 먼저 지정할 것"
        )
    if name not in clips:  # 이름은 목록에서만 찾는다 — 경로로 이어 붙이지 않는다
        raise ValueError(f"없는 DI 클립: {name!r} (있는 것: {', '.join(clips) or '없음'})")
    return clips[name], _sha256(clips[name])


def _cache_key(
    profile_id: str, max_value: float, di_sha: str, ir_sha: str, extra_sha: str | None
) -> str:
    parts = [RENDER_VERSION, profile_id, float(max_value), di_sha, ir_sha]
    parts += [] if extra_sha is None else [extra_sha]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _read_record(meta: Path, wav: Path) -> RenderRecord:
    # 기록된 path는 처음 렌더한 루트 기준(상대 경로일 수 있다) — 지금 루트의 경로로 돌려준다
    record = RenderRecord.model_validate_json(meta.read_text(encoding="utf-8"))
    return record.model_copy(update={"path": wav})


def render_inputs(store: Store, clip: str | None) -> tuple[str, str] | None:
    """렌더에 들어갈 (DI sha256, 기준 IR sha256). 기준 IR이나 클립이 아직 없으면 None.

    `clip`이 None이면 기본 클립이다. 설정 뒤 파일이 바뀌었으면 `render`처럼 에러다.
    """
    if clip is None and default_di_name(store) is None:
        return None
    if _IR_KEY not in (store.read_state("config") or {}):
        return None
    return di_clip(store, clip)[1], reference_ir(store)[1]


def cached(
    store: Store,
    profile_id: str,
    max_value: float,
    di_sha: str,
    ir_sha: str,
    extra_sha: str | None = None,
) -> RenderRecord | None:
    """이미 끝난 렌더의 기록. 없으면 None — 렌더하지 않는다(화면이 피크 축소를 보일 때 쓴다)."""
    key = _cache_key(profile_id, max_value, di_sha, ir_sha, extra_sha)
    meta = store.root / RENDER_DIR / f"{key}.json"
    return _read_record(meta, meta.with_suffix(".wav")) if meta.exists() else None


def render(
    profile_path: Path,
    max_value: float,
    store: Store,
    profile_id: str | None = None,
    clip: str | None = None,
    extra_ir: Path | None = None,
) -> RenderRecord:
    """`profile_id`(파일 sha256)를 아는 호출자는 넘겨라 — 캐시 히트에서 `.nam`을 읽지 않는다.

    `clip`은 청취용 DI 클립 이름(`di_clips`). 없으면 기본 클립.
    `extra_ir`을 주면 앰프 출력에 그 IR을 기준 IR보다 먼저 한 번 더 건다(캐비넷을 두 번 지난 소리).
    """
    ir_path, ir_sha = reference_ir(store)
    di_path, di_sha = di_clip(store, clip)
    extra_sha = None if extra_ir is None else _sha256(extra_ir)  # 없는 파일은 여기서 에러
    max_value = float(max_value)
    nf = None
    if profile_id is None:
        nf = read_nam(profile_path, profile_path.parent)
        profile_id = nf.profile_id
    key = _cache_key(profile_id, max_value, di_sha, ir_sha, extra_sha)
    out_dir = store.root / RENDER_DIR
    wav, meta = out_dir / f"{key}.wav", out_dir / f"{key}.json"
    if meta.exists() and wav.exists():
        return _read_record(meta, wav)

    if nf is None:
        nf = read_nam(profile_path, profile_path.parent)
        if nf.profile_id != profile_id:
            raise ValueError(f"프로파일 파일이 바뀌었다(sha256 불일치): {profile_path}")
    if not nf.submodels:
        raise ValueError(f"렌더 불가({profile_path}): {nf.admission.reason}")
    models = dict(nf.submodels)
    if max_value not in models:
        raise ValueError(f"max_value={max_value} 서브모델 없음 (있는 값: {sorted(models)})")
    try:
        gain_db = measure.input_delta_db(nf.metadata) or 0.0  # 입력 기준이 없으면 DI 그대로
    except ValueError as e:
        raise ValueError(f"렌더 불가({profile_path}): {e}") from e

    di, di_sr = _read_mono(di_path, "DI")
    if di_sr != SAMPLE_RATE:  # `set-di`를 거치지 않은 클립도 있다 — 리샘플하지 않고 거부
        raise ValueError(f"DI는 {SAMPLE_RATE} Hz여야 한다: {di_sr} Hz ({di_path})")
    ir = _read_ir(ir_path, "기준 IR")
    extra = None if extra_ir is None else _read_ir(extra_ir, "추가 IR")
    x = (di * 10 ** (gain_db / 20)).astype(np.float32)
    y = runner.run(runner.load_submodel(models[max_value]), x)
    y = y.astype(np.float64)
    if extra is not None:
        y = fftconvolve(y, extra)
    y = fftconvolve(y, ir)

    meter = pyln.Meter(SAMPLE_RATE)
    loudness = meter.integrated_loudness(y)
    if not isfinite(loudness):
        raise ValueError(f"렌더 출력이 무음이라 라우드니스를 잴 수 없다: {profile_path}")
    y *= 10 ** ((TARGET_LUFS - loudness) / 20)
    peak = float(np.abs(y).max())
    reduction = 0.0
    if peak > 1.0:
        y /= peak
        reduction = 20 * log10(peak)

    # 같은 키를 동시에 렌더해도 다른 요청이 반쯤 쓴 WAV를 읽지 않게 통째로 바꾼다
    buf = io.BytesIO()
    sf.write(buf, y, SAMPLE_RATE, subtype="FLOAT", format="WAV")
    write_bytes_atomic(wav, buf.getvalue())
    record = RenderRecord(
        profile_id=nf.profile_id,
        max_value=max_value,
        di_sha256=di_sha,
        ir_sha256=ir_sha,
        extra_ir_sha256=extra_sha,
        cache_key=key,
        path=wav,
        loudness_lufs=meter.integrated_loudness(y),
        peak_reduction_db=reduction,
    )
    # JSON이 커밋 표시(마지막에 쓴다). None은 뺀다 — 추가 IR 없는 메타는 이전 코드도 읽는다
    write_json_atomic(meta, record.model_dump(mode="json", exclude_none=True))
    return record
