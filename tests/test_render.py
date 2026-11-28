import hashlib
from pathlib import Path

import numpy as np
import pyloudnorm as pyln
import pytest
import soundfile as sf
from fixtures import a2_dict, write_nam

from nam_map import runner
from nam_map.render import RENDER_DIR, SAMPLE_RATE, TARGET_LUFS, set_di, set_reference_ir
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
    with pytest.raises(ValueError, match="0.75"):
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
