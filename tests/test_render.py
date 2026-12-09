import errno
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pyloudnorm as pyln
import pytest
import soundfile as sf
from fixtures import a2_dict, write_nam
from scipy.signal import fftconvolve

from nam_map import runner
from nam_map.measure import INPUT_REF_DBU
from nam_map.nam_file import read_nam
from nam_map.render import (
    RENDER_DIR,
    RENDER_VERSION,
    SAMPLE_RATE,
    TARGET_LUFS,
    cached,
    default_di_name,
    di_clip,
    di_clips,
    render_inputs,
    set_di,
    set_reference_ir,
)
from nam_map.render import render as render_profile
from nam_map.store import Store

DI_S = 1.5


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_wav(path: Path, data: np.ndarray, sr: int = SAMPLE_RATE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, data, sr, subtype="PCM_24")
    return path


def _di(n: int = int(DI_S * SAMPLE_RATE)) -> np.ndarray:
    t = np.arange(n) / SAMPLE_RATE
    return 0.9 * np.sin(2 * np.pi * 220 * t)


def _ir(n: int = 2400, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    ir = rng.standard_normal(n) * np.exp(-np.arange(n) / 300)
    ir[0] = 1.0
    return 0.5 * ir / np.abs(ir).max()


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(root=tmp_path / "local")


@pytest.fixture
def profile(tmp_path: Path) -> Path:
    return write_nam(tmp_path / "models", a2_dict({"gear_type": "amp"}))


@pytest.fixture
def ready(store: Store, tmp_path: Path) -> tuple[Path, Path]:
    di = _write_wav(tmp_path / "local" / "di" / "clip.wav", _di())
    ir = _write_wav(tmp_path / "ir.wav", _ir())
    set_di(store, di)
    set_reference_ir(store, ir)
    return di, ir


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """실제 함수를 감싸 호출 횟수만 센다."""
    counts = {"load_submodel": 0, "run": 0}
    for name in counts:
        real = getattr(runner, name)

        def wrapped(*a, _real=real, _name=name):
            counts[_name] += 1
            return _real(*a)

        monkeypatch.setattr(runner, name, wrapped)
    return counts


# --- 설정 ---


def test_set_di_and_ir_store_path_and_sha256_and_keep_other_config(store: Store, tmp_path: Path):
    store.write_state("config", {"other": 1})
    di = _write_wav(tmp_path / "di.wav", _di())
    ir = _write_wav(tmp_path / "ir.wav", _ir())
    set_di(store, di)
    set_reference_ir(store, ir)
    assert store.read_state("config") == {
        "other": 1,
        "di": {"path": str(di.resolve()), "sha256": _sha(di)},
        "reference_ir": {"path": str(ir.resolve()), "sha256": _sha(ir)},
    }


@pytest.mark.parametrize(
    ("data", "sr", "match"),
    [
        (np.full(48000, 0.1), 44100, "48000"),
        (np.zeros((48000, 2)), 48000, "mono"),
        (np.zeros(0), 48000, "비어"),
    ],
)
def test_set_di_rejects_wrong_format(store, tmp_path, data, sr, match):
    with pytest.raises(ValueError, match=match):
        set_di(store, _write_wav(tmp_path / "di.wav", data, sr))
    assert store.read_state("config") is None


def test_set_reference_ir_rejects_stereo_and_silence(store, tmp_path):
    with pytest.raises(ValueError, match="mono"):
        set_reference_ir(store, _write_wav(tmp_path / "s.wav", np.zeros((100, 2)) + 0.1))
    with pytest.raises(ValueError, match="무음"):
        set_reference_ir(store, _write_wav(tmp_path / "z.wav", np.zeros(100)))
    assert store.read_state("config") is None


def test_set_reference_ir_missing_file(store, tmp_path):
    with pytest.raises(FileNotFoundError):
        set_reference_ir(store, tmp_path / "nope.wav")


# --- DI 클립 목록·선택 ---


def _resolved(clips: dict[str, Path]) -> dict[str, Path]:
    return {name: path.resolve() for name, path in clips.items()}


def test_di_clips_list_default_then_library_wavs_by_file_stem(store, ready):
    di, _ = ready  # 기본 클립이 <root>/di/ 안에 있다
    riff = _write_wav(store.root / "di" / "riff.wav", 0.5 * _di())
    (store.root / "di" / "SOURCE.md").write_text("출처")
    (store.root / "di" / "folder.wav").mkdir()  # 파일이 아닌 것은 목록에 없다
    assert _resolved(di_clips(store)) == {"clip": di.resolve(), "riff": riff.resolve()}
    assert default_di_name(store) == "clip"


def test_di_clips_put_the_default_first(store, tmp_path):
    set_di(store, _write_wav(tmp_path / "elsewhere" / "zz_take.wav", _di()))
    _write_wav(store.root / "di" / "aa_riff.wav", _di())
    assert list(di_clips(store)) == ["zz_take", "aa_riff"]


def test_symlinked_clips_are_named_by_the_link(store, tmp_path):
    a = _write_wav(tmp_path / "data" / "take_03.wav", _di())
    b = _write_wav(tmp_path / "data2" / "take_03.wav", 0.5 * _di())
    (store.root / "di").mkdir(parents=True)
    (store.root / "di" / "riff.wav").symlink_to(a)
    (store.root / "di" / "lead.wav").symlink_to(b)  # 대상 이름이 같아도 겹치지 않는다
    assert _resolved(di_clips(store)) == {"lead": b.resolve(), "riff": a.resolve()}


def test_di_clips_include_a_default_outside_the_library(store, tmp_path):
    take = _write_wav(tmp_path / "elsewhere" / "take.wav", _di())
    set_di(store, take)
    riff = _write_wav(store.root / "di" / "riff.wav", _di())
    assert _resolved(di_clips(store)) == {"take": take.resolve(), "riff": riff.resolve()}


def test_di_clips_empty_without_default_or_library(store):
    assert (di_clips(store), default_di_name(store)) == ({}, None)


def test_di_clip_names_must_be_unique(store, tmp_path):
    set_di(store, _write_wav(tmp_path / "elsewhere" / "clip.wav", _di()))
    _write_wav(store.root / "di" / "clip.wav", 0.5 * _di())
    with pytest.raises(ValueError, match="겹친다"):
        di_clips(store)
    with pytest.raises(ValueError, match="겹친다"):
        di_clip(store)  # 기본 클립을 쓸 때도 거부한다


def test_set_di_refuses_a_name_taken_by_a_library_clip(store, tmp_path):
    _write_wav(store.root / "di" / "clip.wav", _di())
    with pytest.raises(ValueError, match="겹친다"):
        set_di(store, _write_wav(tmp_path / "elsewhere" / "clip.wav", 0.5 * _di()))
    assert store.read_state("config") is None


def test_unreadable_library_clip_is_a_value_error(store, ready, profile):
    (store.root / "di" / "junk.wav").write_bytes(b"not audio")
    with pytest.raises(ValueError, match=r"junk\.wav"):
        render_profile(profile, 1.0, store, clip="junk")


# --- 렌더: 입력 누락 ---


def test_render_without_reference_ir_errors(store, tmp_path, profile):
    set_di(store, _write_wav(tmp_path / "di.wav", _di()))
    with pytest.raises(ValueError, match="set-reference-ir"):
        render_profile(profile, 1.0, store)


def test_render_without_di_errors(store, tmp_path, profile):
    set_reference_ir(store, _write_wav(tmp_path / "ir.wav", _ir()))
    with pytest.raises(ValueError, match="DI"):
        render_profile(profile, 1.0, store)


def test_render_errors_when_ir_changed_after_setting(store, ready, profile):
    _, ir = ready
    _write_wav(ir, _ir(seed=1))
    with pytest.raises(ValueError, match="sha256"):
        render_profile(profile, 1.0, store)


def test_render_unknown_max_value_errors(store, ready, profile):
    with pytest.raises(ValueError, match=r"0\.75"):
        render_profile(profile, 0.75, store)


def test_render_non_a2_errors(store, ready, tmp_path):
    path = write_nam(tmp_path / "models", {"architecture": "WaveNet"}, name="w.nam")
    with pytest.raises(ValueError, match="A2 아님"):
        render_profile(path, 1.0, store)


# --- 렌더: 결과 ---


def test_render_record_and_output(store, ready, profile):
    di, ir = ready
    rec = render_profile(profile, 1.0, store)
    assert (rec.profile_id, rec.max_value, rec.di_sha256, rec.ir_sha256) == (
        _sha(profile),
        1.0,
        _sha(di),
        _sha(ir),
    )
    assert rec.path == store.root / RENDER_DIR / f"{rec.cache_key}.wav"
    y, sr = sf.read(rec.path)
    assert sr == SAMPLE_RATE
    assert y.shape == (sf.info(di).frames + sf.info(ir).frames - 1,)
    assert rec.peak_reduction_db == 0.0
    measured = pyln.Meter(SAMPLE_RATE).integrated_loudness(y)
    assert measured == pytest.approx(TARGET_LUFS, abs=0.05)
    assert rec.loudness_lufs == pytest.approx(measured, abs=0.05)


def test_cache_key_changes_with_each_input(store, ready, profile, tmp_path):
    di, ir = ready
    base = render_profile(profile, 1.0, store).cache_key
    other_mv = render_profile(profile, 0.5, store).cache_key
    _write_wav(ir, _ir(seed=2))
    set_reference_ir(store, ir)
    other_ir = render_profile(profile, 1.0, store).cache_key
    _write_wav(di, 0.5 * _di())
    set_di(store, di)
    other_di = render_profile(profile, 1.0, store).cache_key
    other_profile = render_profile(
        write_nam(tmp_path / "models", a2_dict({"gear_type": "amp"}, seed=7), name="b.nam"),
        1.0,
        store,
    ).cache_key
    keys = [base, other_mv, other_ir, other_di, other_profile]
    assert len(set(keys)) == len(keys)


def test_render_with_a_named_clip_uses_that_clip(store, ready, profile):
    riff = _write_wav(store.root / "di" / "riff.wav", 0.5 * _di())
    default = render_profile(profile, 1.0, store)
    chosen = render_profile(profile, 1.0, store, clip="riff")
    assert (chosen.di_sha256, chosen.ir_sha256) == (_sha(riff), default.ir_sha256)
    assert chosen.cache_key != default.cache_key
    assert render_profile(profile, 1.0, store, clip="clip") == default  # 기본 클립을 이름으로 고름


# "../../ir"는 경로를 이어 붙이면 tmp/ir.wav(실제 파일)에 닿는다 — 목록 조회만 해야 한다
@pytest.mark.parametrize("name", ["nope", "../../ir", "clip.wav", ""])
def test_render_unknown_clip_name_errors(store, ready, profile, name):
    with pytest.raises(ValueError, match="없는 DI 클립"):
        render_profile(profile, 1.0, store, clip=name)
    assert list((store.root / RENDER_DIR).glob("*.json")) == []


@pytest.mark.parametrize(
    ("data", "sr", "match"),
    [(np.full(48000, 0.1), 44100, "48000"), (np.zeros((4800, 2)) + 0.1, SAMPLE_RATE, "mono")],
)
def test_render_rejects_a_library_clip_in_the_wrong_format(store, ready, profile, data, sr, match):
    _write_wav(store.root / "di" / "bad.wav", data, sr)  # set-di를 거치지 않은 클립
    with pytest.raises(ValueError, match=match):
        render_profile(profile, 1.0, store, clip="bad")
    assert list((store.root / RENDER_DIR).glob("*.json")) == []


def test_cache_hit_skips_model(store, ready, profile, calls):
    first = render_profile(profile, 1.0, store)
    assert calls == {"load_submodel": 1, "run": 1}
    second = render_profile(profile, 1, store)  # int 1과 1.0은 같은 키
    assert calls == {"load_submodel": 1, "run": 1}
    assert second == first


def test_cache_hit_with_known_profile_id_does_not_reread_nam(store, ready, profile, monkeypatch):
    import nam_map.render as render_mod

    first = render_profile(profile, 1.0, store)

    def boom(*a, **kw):
        raise AssertionError(".nam을 다시 읽었다")

    monkeypatch.setattr(render_mod, "read_nam", boom)
    assert render_profile(profile, 1.0, store, profile_id=_sha(profile)) == first


def test_cache_hit_returns_the_path_under_the_current_root(tmp_path, profile, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rel = Store(root=Path("local"))  # CLI 기본값처럼 상대 경로 루트로 처음 렌더한다
    set_di(rel, _write_wav(tmp_path / "di.wav", _di()))
    set_reference_ir(rel, _write_wav(tmp_path / "ir.wav", _ir()))
    first = render_profile(profile, 1.0, rel)
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.chdir(other)  # 다른 작업 디렉터리에서 같은 루트를 절대 경로로 연다
    hit = render_profile(profile, 1.0, Store(root=tmp_path / "local"))
    assert (hit.cache_key, hit.path) == (first.cache_key, tmp_path / first.path)
    assert hit.path.is_file()


def test_render_with_stale_profile_id_errors_on_cache_miss(store, ready, profile):
    with pytest.raises(ValueError, match="바뀌었다"):
        render_profile(profile, 1.0, store, profile_id="0" * 64)


def test_ir_at_other_sample_rate_is_resampled(store, tmp_path, profile):
    di = _write_wav(tmp_path / "di.wav", _di())
    ir_441 = _ir(n=4410)
    set_di(store, di)
    set_reference_ir(store, _write_wav(tmp_path / "ir441.wav", ir_441, 44100))
    y, _ = sf.read(render_profile(profile, 1.0, store).path)
    assert y.shape == (sf.info(di).frames + len(ir_441) * SAMPLE_RATE // 44100 - 1,)


def test_peak_over_full_scale_is_scaled_down_and_recorded(store, ready, profile, monkeypatch):
    def sparse(model, x):  # 실제 run과 같은 계약: 같은 길이 float32
        y = np.zeros_like(x)
        y[::24000] = 0.5
        return y

    monkeypatch.setattr(runner, "run", sparse)
    rec = render_profile(profile, 1.0, store)
    y, _ = sf.read(rec.path)
    assert np.abs(y).max() == pytest.approx(1.0, abs=1e-6)
    assert rec.peak_reduction_db > 0.0
    assert rec.loudness_lufs == pytest.approx(TARGET_LUFS - rec.peak_reduction_db, abs=0.05)


def test_silent_model_output_errors(store, ready, profile, monkeypatch):
    monkeypatch.setattr(runner, "run", lambda model, x: np.zeros_like(x))
    with pytest.raises(ValueError, match="무음"):
        render_profile(profile, 1.0, store)
    assert list((store.root / RENDER_DIR).glob("*.json")) == []


# --- 입력 기준(측정과 같이 12 dBu에 맞춘 세기로 친다) ---


def _leveled(tmp_path: Path, level: object, name: str = "leveled.nam") -> Path:
    meta = {"gear_type": "amp"} if level is None else {"gear_type": "amp", "input_level_dbu": level}
    return write_nam(tmp_path / "models", a2_dict(meta), name=name)


@pytest.mark.parametrize("level", [18.0, 6.0, INPUT_REF_DBU, None], ids=["18", "6", "ref", "none"])
def test_a_capture_is_driven_as_hard_as_the_measurement_drives_it(
    store, ready, tmp_path, monkeypatch, level
):
    di, _ = ready
    seen, real = [], runner.run

    def spy(model, x):
        seen.append(x.copy())
        return real(model, x)

    monkeypatch.setattr(runner, "run", spy)
    render_profile(_leveled(tmp_path, level), 1.0, store)
    gain_db = 0.0 if level is None else INPUT_REF_DBU - level
    x, _ = sf.read(di, dtype="float32")
    assert len(seen) == 1
    np.testing.assert_allclose(seen[0], x * np.float32(10 ** (gain_db / 20)), rtol=1e-6)


@pytest.mark.parametrize("level", ["loud", True], ids=["text", "bool"])
def test_an_unusable_input_level_is_an_error(store, ready, tmp_path, level):
    # prerender는 오류를 메시지로 묶어 로그에 남긴다 — 어느 파일인지 메시지에 있어야 한다
    with pytest.raises(ValueError, match=r"leveled\.nam.*input_level_dbu"):
        render_profile(_leveled(tmp_path, level), 1.0, store)
    assert list((store.root / RENDER_DIR).glob("*.json")) == []


# 렌더 계산이 RENDER_VERSION을 올리지 않은 채 바뀌면 옛 소리가 캐시로 남는다. torch 없는 러너로
# 만든 소리의 기본 경로(입력 맞춤·기준 IR·라우드니스 맞춤)를 묶는다 — 피크 축소·추가 IR 경로는
# 이 값으로 묶이지 않는다. 값을 바꿀 때는 RENDER_VERSION도 올린다
PINNED_RENDER = {
    2: {
        "loudness_lufs": -25.000000000000004,
        "peak_reduction_db": 0.0,
        "abs_sum": 4270.6573919549655,
        "energy": 282.82420083915883,
    },
}


def test_render_output_stays_pinned_while_the_render_version_stays(
    store, ready, tmp_path, monkeypatch
):
    def run(model, x):  # 비대칭 tanh: 입력 세기에 따라 소리 결이 바뀐다
        return (np.tanh(4 * x.astype(np.float64) + 0.2) - np.tanh(0.2)).astype(np.float32)

    monkeypatch.setattr(runner, "run", run)
    rec = render_profile(_leveled(tmp_path, 18.0), 1.0, store)
    y, _ = sf.read(rec.path, dtype="float64")
    got = {
        "loudness_lufs": rec.loudness_lufs,
        "peak_reduction_db": rec.peak_reduction_db,
        "abs_sum": float(np.abs(y).sum()),
        "energy": float((y**2).sum()),  # 부호 있는 합은 상쇄로 플랫폼 오차가 커져 쓰지 않는다
    }
    assert got == pytest.approx(PINNED_RENDER[RENDER_VERSION], rel=1e-6, abs=1e-9), (
        "렌더 출력이 바뀌었다 — RENDER_VERSION을 올리고 값을 갱신"
    )


# --- 추가 IR(Gate 0 기준 예시의 '캐비넷을 한 번 더') ---

LEGACY_META_KEYS = [
    "profile_id",
    "max_value",
    "di_sha256",
    "ir_sha256",
    "cache_key",
    "path",
    "loudness_lufs",
    "peak_reduction_db",
]


def _key(*parts) -> str:
    return hashlib.sha256(json.dumps(list(parts)).encode()).hexdigest()


def _expected(profile: Path, di: Path, *irs: np.ndarray) -> np.ndarray:
    """렌더가 내야 할 소리를 픽스처에서 직접 계산한다: 앰프 → IR들(순서대로) → TARGET_LUFS.

    픽스처에는 입력 기준이 없어 입력 이득이 없다(입력 맞춤은 위 입력 기준 테스트가 본다).
    """
    nf = read_nam(profile, profile.parent)
    x, _ = sf.read(di, dtype="float32")
    y = runner.run(runner.load_submodel(dict(nf.submodels)[1.0]), x).astype(np.float64)
    for ir in irs:
        y = fftconvolve(y, ir)
    y *= 10 ** ((TARGET_LUFS - pyln.Meter(SAMPLE_RATE).integrated_loudness(y)) / 20)
    assert np.abs(y).max() <= 1.0  # 피크 축소가 끼지 않는 픽스처여야 한다
    return y.astype(np.float32)


def _read_back(path: Path) -> np.ndarray:
    return sf.read(path, dtype="float64")[0]


def test_render_without_extra_ir_keeps_the_meta_and_sound(store, ready, profile, calls):
    di, ir = ready
    rec = render_profile(profile, 1.0, store)
    # 렌더 버전이 키 맨 앞에 있어, 계산이 바뀌기 전에 만든 소리는 캐시로 쓰지 않는다
    assert rec.cache_key == _key(RENDER_VERSION, _sha(profile), 1.0, _sha(di), _sha(ir))
    assert rec.extra_ir_sha256 is None
    meta = store.root / RENDER_DIR / f"{rec.cache_key}.json"
    assert list(json.loads(meta.read_text())) == LEGACY_META_KEYS  # 이전 코드도 읽는 모양 그대로
    got, sr = sf.read(rec.path, dtype="float32")
    assert (sr, sf.info(rec.path).subtype) == (SAMPLE_RATE, "FLOAT")
    np.testing.assert_allclose(got, _expected(profile, di, _read_back(ir)), atol=1e-6)
    # 키 8개짜리 메타는 그대로 캐시 히트다
    assert calls == {"load_submodel": 2, "run": 2}  # 렌더 1번 + 위 기대값 계산 1번
    assert render_profile(profile, 1.0, store, extra_ir=None) == rec
    assert calls == {"load_submodel": 2, "run": 2}


def test_extra_ir_is_convolved_before_the_reference_ir(store, ready, profile, tmp_path):
    di, ir = ready
    cab = _write_wav(tmp_path / "cab.wav", _ir(n=1200, seed=5))
    base = render_profile(profile, 1.0, store)
    rec = render_profile(profile, 1.0, store, extra_ir=cab)
    assert (rec.profile_id, rec.di_sha256, rec.ir_sha256, rec.extra_ir_sha256) == (
        base.profile_id,
        base.di_sha256,
        base.ir_sha256,
        _sha(cab),
    )
    assert rec.cache_key == _key(RENDER_VERSION, _sha(profile), 1.0, _sha(di), _sha(ir), _sha(cab))
    assert rec.path == store.root / RENDER_DIR / f"{rec.cache_key}.wav"
    got, _ = sf.read(rec.path, dtype="float32")
    want = _expected(profile, di, _read_back(cab), _read_back(ir))
    assert got.shape == (sf.info(di).frames + 1200 - 1 + sf.info(ir).frames - 1,)
    np.testing.assert_allclose(got, want, atol=1e-6)
    plain, _ = sf.read(base.path, dtype="float32")
    assert float(np.abs(got[: len(plain)] - plain).max()) > 1e-3  # 추가 IR 없는 소리와 다르다
    assert rec.loudness_lufs == pytest.approx(TARGET_LUFS, abs=0.05)  # 라우드니스 맞춤은 같다
    assert render_profile(profile, 1.0, store, extra_ir=cab) == rec  # 캐시 히트
    meta = json.loads((store.root / RENDER_DIR / f"{rec.cache_key}.json").read_text())
    assert set(meta) == {*LEGACY_META_KEYS, "extra_ir_sha256"}


def test_extra_ir_at_other_sample_rate_is_resampled_like_the_reference_ir(
    store, ready, profile, tmp_path
):
    di, ir = ready
    cab_441 = _ir(n=4410, seed=5)
    cab = _write_wav(tmp_path / "cab441.wav", cab_441, 44100)
    y, _ = sf.read(render_profile(profile, 1.0, store, extra_ir=cab).path)
    n_cab = len(cab_441) * SAMPLE_RATE // 44100
    assert y.shape == (sf.info(di).frames + n_cab - 1 + sf.info(ir).frames - 1,)


@pytest.mark.parametrize(
    ("data", "match"),
    [(b"not audio", "junk.wav"), (np.zeros((100, 2)) + 0.1, "mono"), (np.zeros(100), "무음")],
    ids=["not-audio", "stereo", "silent"],
)
def test_unusable_extra_ir_is_an_error(store, ready, profile, tmp_path, data, match):
    cab = tmp_path / "junk.wav"
    if isinstance(data, bytes):
        cab.write_bytes(data)
    else:
        _write_wav(cab, data)
    with pytest.raises(ValueError, match=match):
        render_profile(profile, 1.0, store, extra_ir=cab)
    assert list((store.root / RENDER_DIR).glob("*.json")) == []


def test_missing_extra_ir_is_an_error(store, ready, profile, tmp_path):
    with pytest.raises(FileNotFoundError):
        render_profile(profile, 1.0, store, extra_ir=tmp_path / "nope.wav")
    assert list((store.root / RENDER_DIR).glob("*.json")) == []


class _DiskFull:
    """임시 파일 쓰기가 앞 절반만 디스크에 닿고 ENOSPC로 끝난다(실제 디스크가 찰 때와 같다)."""

    def __init__(self, f):
        self.f = f

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.f.close()

    def write(self, data):
        self.f.write(bytes(data)[: len(data) // 2])
        self.f.flush()
        raise OSError(errno.ENOSPC, "No space left on device")


def test_a_rewrite_cut_off_midway_leaves_the_cached_wav_whole(store, ready, profile, monkeypatch):
    """같은 키를 다시 렌더하다 쓰기가 끊겨도 최종 경로의 WAV는 온전하다(#3: 동시 렌더 경쟁)."""
    first = render_profile(profile, 1.0, store)
    whole = first.path.read_bytes()
    first.path.with_suffix(".json").unlink()  # 메타가 없으면 캐시 미스 — 동시에 시작한 렌더와 같다
    real = os.fdopen
    monkeypatch.setattr(os, "fdopen", lambda fd, mode: _DiskFull(real(fd, mode)))
    with pytest.raises(OSError, match="No space"):
        render_profile(profile, 1.0, store)
    assert first.path.read_bytes() == whole
    # 임시 파일도 남지 않는다
    assert [p.name for p in (store.root / RENDER_DIR).iterdir()] == [first.path.name]


def test_a_new_render_reaches_the_final_path_only_as_a_whole_file(
    store, ready, profile, monkeypatch
):
    """다시 렌더한 WAV는 다 쓴 임시 파일을 바꿔 넣을 때 한 번에 바뀐다 — 그 전까지는 이전 파일."""
    first = render_profile(profile, 1.0, store)
    old = first.path.read_bytes()
    first.path.with_suffix(".json").unlink()
    monkeypatch.setattr(runner, "run", lambda model, x: x[::-1].copy())  # 다른 소리, 같은 계약
    seen, real = [], os.replace

    def spy(src, dst):
        dst = Path(dst)
        seen.append((dst, dst.read_bytes() if dst.exists() else None, Path(src).read_bytes()))
        real(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    new = render_profile(profile, 1.0, store).path.read_bytes()
    assert new != old
    assert [s for s in seen if s[0] == first.path] == [(first.path, old, new)]


def test_cached_reads_a_finished_render_without_rendering(store, ready, profile, tmp_path, calls):
    di, ir = ready
    cab = _write_wav(tmp_path / "cab.wav", _ir(n=1200, seed=5))
    pid, di_sha, ir_sha = _sha(profile), _sha(di), _sha(ir)
    assert cached(store, pid, 1.0, di_sha, ir_sha) is None
    plain = render_profile(profile, 1.0, store)
    cabbed = render_profile(profile, 1.0, store, extra_ir=cab)
    assert calls == {"load_submodel": 2, "run": 2}
    got = [
        cached(store, pid, 1.0, di_sha, ir_sha),
        cached(store, pid, 1, di_sha, ir_sha, _sha(cab)),  # int 1과 1.0은 같은 키
        cached(store, pid, 0.5, di_sha, ir_sha),
    ]
    assert got == [plain, cabbed, None]
    assert calls == {"load_submodel": 2, "run": 2}


def test_render_inputs_are_the_clip_and_ir_sha_or_none_before_both_are_set(store, tmp_path):
    di = _write_wav(tmp_path / "local" / "di" / "clip.wav", _di())
    ir = _write_wav(tmp_path / "ir.wav", _ir())
    riff = _write_wav(tmp_path / "local" / "di" / "riff.wav", 0.5 * _di())
    assert render_inputs(store, "riff") is None  # 기준 IR 없음
    set_reference_ir(store, ir)
    assert render_inputs(store, None) is None  # 기본 클립 없음
    assert render_inputs(store, "riff") == (_sha(riff), _sha(ir))
    set_di(store, di)
    assert render_inputs(store, None) == (_sha(di), _sha(ir))
    _write_wav(ir, _ir(seed=3))
    with pytest.raises(ValueError, match="sha256 불일치"):  # 바뀐 파일은 덮지 않는다
        render_inputs(store, None)
