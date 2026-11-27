"""테스트용 합성 `.nam` 픽스처. 실제 모델 파일은 커밋하지 않으므로 코드로 만든다.

키 구성은 실제 A2 파일의 WaveNet 서브모델과 같다(FiLM 8종, slimmable, kernel_sizes 목록 등).
메타데이터 값은 지어낸 값이다.
"""

import json
from pathlib import Path
from typing import Any

import torch
from nam.models._from_nam import _init_wavenet

_FILM_KEYS = (
    "conv_pre_film",
    "conv_post_film",
    "input_mixin_pre_film",
    "input_mixin_post_film",
    "activation_pre_film",
    "activation_post_film",
    "layer1x1_post_film",
    "head1x1_post_film",
)


def _layer_config() -> dict[str, Any]:
    n = 2
    return {
        "input_size": 1,
        "condition_size": 1,
        "head": {"out_channels": 1, "kernel_size": 2, "bias": True},
        "channels": 4,
        "kernel_sizes": [3] * n,
        "dilations": [1, 2],
        "activation": [{"type": "LeakyReLU", "negative_slope": 0.01}] * n,
        "bottleneck": 4,
        "head1x1": {"active": False, "out_channels": 1, "groups": 1},
        "layer1x1": {"active": True, "groups": 1},
        "groups_input": 1,
        "groups_input_mixin": 1,
        **{k: {"active": False, "shift": True, "groups": 1} for k in _FILM_KEYS},
        "gating_mode": ["none"] * n,
        "secondary_activation": [None] * n,
        "slimmable": None,
    }


def wavenet_submodel(seed: int = 0, sample_rate: float = 48000.0) -> dict[str, Any]:
    """아주 작은 WaveNet `.nam` dict. 같은 seed면 같은 가중치."""
    cfg = {"layers": [_layer_config()], "head": None, "head_scale": 0.02}
    torch.manual_seed(seed)
    model = _init_wavenet(cfg, sample_rate)
    return {
        "version": "0.7.0",
        "metadata": {"loudness": -20.0, "gain": 0.5},
        "architecture": "WaveNet",
        "config": cfg,
        "weights": [float(w) for w in model._export_weights()],
        "sample_rate": sample_rate,
    }


def a2_dict(
    metadata: dict[str, Any] | None = None,
    sample_rate: float = 48000,
    seed: int = 0,
) -> dict[str, Any]:
    """`SlimmableContainer` A2 dict: 서브모델 2개(`max_value` 0.5 / 1.0)."""
    return {
        "version": "0.7.0",
        "architecture": "SlimmableContainer",
        "config": {
            "submodels": [
                {"max_value": 0.5, "model": wavenet_submodel(seed, sample_rate)},
                {"max_value": 1.0, "model": wavenet_submodel(seed + 1, sample_rate)},
            ]
        },
        "weights": [],
        "sample_rate": sample_rate,
        "metadata": {} if metadata is None else metadata,
    }


def write_nam(
    root: Path, data: dict[str, Any] | str, tone_id: str | None = "1001", name: str = "m.nam"
) -> Path:
    """`root/<tone_id>/<name>`(tone_id가 None이면 `root/<name>`)에 쓴다. str이면 그대로 쓴다."""
    directory = root if tone_id is None else root / tone_id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return path
