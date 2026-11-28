import json

import numpy as np
import torch
from fixtures import a2_dict, wavenet_submodel, write_nam
from nam.models._from_nam import init_from_nam


def test_wavenet_submodel_round_trips_through_init_from_nam():
    sub = wavenet_submodel(seed=0)
    model = init_from_nam(sub)
    x = torch.from_numpy(np.random.default_rng(0).standard_normal(4800).astype(np.float32))
    with torch.no_grad():
        y = model(x[None])[0].numpy()
    assert y.shape == x.shape
    assert np.isfinite(y).all()
    # 가중치를 그대로 다시 꺼내면 원래 리스트와 같다(직렬화 왕복 무손실)
    assert [float(w) for w in model._export_weights()] == sub["weights"]


def test_wavenet_submodel_is_deterministic_per_seed():
    assert wavenet_submodel(seed=3)["weights"] == wavenet_submodel(seed=3)["weights"]
    assert wavenet_submodel(seed=3)["weights"] != wavenet_submodel(seed=4)["weights"]


def test_a2_dict_wraps_two_submodels_with_max_values():
    meta = {"gear_type": "amp", "gear_make": "Acme", "gear_model": "Test 100"}
    d = a2_dict(metadata=meta)
    assert d["architecture"] == "SlimmableContainer"
    assert d["weights"] == []
    assert d["sample_rate"] == 48000
    assert d["metadata"] == meta
    assert [s["max_value"] for s in d["config"]["submodels"]] == [0.5, 1.0]
    for sub in d["config"]["submodels"]:
        model = init_from_nam(sub["model"])
        x = torch.zeros(1, 2048)
        with torch.no_grad():
            y = model(x)
        assert y.shape == x.shape
        assert torch.isfinite(y).all()


def test_write_nam_writes_json_under_tone_dir(tmp_path):
    d = a2_dict(metadata={"gear_type": "amp"})
    path = write_nam(tmp_path, d, tone_id="1001", name="m1.nam")
    assert path == tmp_path / "1001" / "m1.nam"
    assert json.loads(path.read_text()) == d


def test_write_nam_raw_text_and_root_level(tmp_path):
    path = write_nam(tmp_path, "{broken", tone_id=None, name="b.nam")
    assert path == tmp_path / "b.nam"
    assert path.read_text() == "{broken"
