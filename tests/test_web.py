"""로컬 화면(계획 3.9): 127.0.0.1 바인드, 순위표·Gate 0 결정·골든 지정·추천·블라인드·Q_tech 청취."""

import http.client
import threading
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
import pytest
import soundfile as sf
from pipeline_fixtures import build_library, by_name, write_gate0_thresholds

from nam_map import archetypes, pipeline, recommend, render, verify, web

W = np.linspace(0.1, 1.0, 32)


@pytest.fixture
def app(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    server = web.make_server(store, W, port=0)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield store, entries, f"http://127.0.0.1:{server.server_address[1]}", tmp_path
    server.shutdown()
    server.server_close()


def _get(url, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {})) as r:
            return r.status, r.headers["Content-Type"], r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers["Content-Type"], e.read()


def _post(url, data, headers=None):
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, body, headers=headers or {}, method="POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def _configure_audio(store, tmp_path):
    ir, di = tmp_path / "ir.wav", tmp_path / "di.wav"
    sf.write(ir, np.r_[1.0, np.zeros(99)].astype(np.float32), 48000)
    sf.write(di, (0.1 * np.sin(np.arange(48000) / 10)).astype(np.float32), 48000)
    render.set_reference_ir(store, ir)
    render.set_di(store, di)
    return render.reference_ir(store)[1]


def test_binds_loopback_only(app):
    store, *_ = app
    server = web.make_server(store, W, port=0)
    assert server.server_address[0] == "127.0.0.1"
    server.server_close()


def test_index_lists_every_profile_with_status(app):
    store, entries, base, _ = app
    status, ctype, body = _get(base + "/")
    html = body.decode()
    assert (status, ctype) == (200, "text/html; charset=utf-8")
    profiles = pipeline.list_profiles(store)
    judg = pipeline.gate0_judgments(store, profiles)
    n_review = sum(d.verdict == "needs_review" for d in judg.values())
    assert html.count('data-status="needs_review"') == n_review
    assert html.count("<tr data-status=") == len(profiles)
    assert html.count('data-status="excluded"') == sum(
        p.admission.status.value == "excluded" for p in profiles
    )


def test_audio_requires_reference_ir(app):
    store, entries, base, _ = app
    pid = by_name(entries)["cal-near"].profile_id
    status, _, body = _get(f"{base}/audio/{pid}")
    assert status == 409
    assert "기준 IR" in body.decode()


def test_audio_renders_and_logs_ir_sha(app):
    store, entries, base, tmp_path = app
    sha = _configure_audio(store, tmp_path)
    pid = by_name(entries)["cal-near"].profile_id
    status, ctype, body = _get(f"{base}/audio/{pid}")
    assert (status, ctype, body[:4]) == (200, "audio/wav", b"RIFF")
    rec = [r for r in store.read_state("listening") if r["kind"] == "play"]
    assert [(r["profile_id"], r["ir_sha256"]) for r in rec] == [(pid, sha)]


def test_gate0_decision_post(app):
    store, entries, base, tmp_path = app
    sha = _configure_audio(store, tmp_path)
    pid = by_name(entries)["cal-near"].profile_id
    status, _, body = _get(base + "/gate0")
    assert status == 200 and body.decode().count('name="profile_id"') == sum(
        d.verdict == "needs_review"
        for d in pipeline.gate0_judgments(store, pipeline.list_profiles(store)).values()
    )
    status, _ = _post(base + "/gate0/decide", {"profile_id": pid, "decision": "pass"})
    assert status == 200
    assert pipeline.gate0_decisions(store) == {pid: "pass"}
    (rec,) = [r for r in store.read_state("listening") if r["kind"] == "gate0_decision"]
    assert rec["ir_sha256"] == sha
    status, body = _post(base + "/gate0/decide", {"profile_id": pid, "decision": "nope"})
    assert status == 400


def test_golden_and_recommend_pages(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    status, _, body = _get(base + "/recommend?archetype=Clean_Glassy_Funk")
    assert status == 409
    assert "골든 캡처 지정 필요: Clean_Glassy_Funk" in body.decode()
    lb = recommend.load_library(store, W)
    status, _ = _post(base + "/golden", {"archetype": "Clean_Glassy_Funk", "profile_id": lb.ids[0]})
    assert status == 200
    assert [g.profile_id for g in archetypes.get(store, "Clean_Glassy_Funk").goldens] == [lb.ids[0]]
    status, _, body = _get(base + "/recommend?archetype=Clean_Glassy_Funk")
    html = body.decode()
    assert status == 200
    want = recommend.recommend(store, "Clean_Glassy_Funk", W)
    for m in recommend.METHODS:
        for r in want["methods"][m]["top5"]:
            assert f'data-method="{m}" data-rank="{r.rank}" data-profile="{r.profile_id}"' in html
    assert html.count("<tr data-method=") == 10


def test_blind_flow_hides_identity_and_grades(app, monkeypatch):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    lb = recommend.load_library(store, W)
    for g in lb.ids[:2]:
        archetypes.set_golden(store, "Blues_EoB_Vocal", g)
    monkeypatch.setattr(
        recommend,
        "hidden_golden",
        lambda lb, g: {m: {"trials": 10, "hits": 10, "rate": 1.0} for m in recommend.METHODS},
    )
    ts = verify.blind_make(store, "baseline", 2, W)
    status, _, body = _get(base + "/blind?method=baseline")
    html = body.decode()
    assert status == 200
    assert all(o not in html for o in ts.trials[0].options)  # 이름·hash 숨김
    assert html.count('name="choice"') == 3
    # 보기 오디오는 이름 없이 서버에서 그 프로파일로 풀린다(= /audio/<hash>와 같은 응답)
    for k, pid in enumerate(ts.trials[0].options):
        got = _get(f"{base}/blind-audio?method=baseline&trial=0&option={k}")
        assert got == _get(f"{base}/audio/{pid}")
    assert _get(f"{base}/blind-audio?method=baseline&trial=0&option=golden") == _get(
        f"{base}/audio/{ts.trials[0].golden}"
    )
    for i, t in enumerate(ts.trials):
        choice = (
            t.options.index(t.recommendation)
            if i < 6
            else (t.options.index(next(o for o in t.options if o != t.recommendation)))
        )
        status, _ = _post(base + "/blind", {"method": "baseline", "trial": i, "choice": choice})
        assert status == 200
    (g,) = [r for r in store.read_state("listening") if r["kind"] == "blind_grade"]
    assert (g["n_correct"], g["passed"]) == (6, False)


def test_qtech_listen_submits_ranks(app, tmp_path):
    store, entries, base, tmp = app
    _configure_audio(store, tmp)
    sample = verify.qtech_sample(store, seed=1)
    status, _, body = _get(base + "/qtech")
    assert status == 200 and body.decode().count('name="rank"') == len(sample)
    ranks = list(range(1, len(sample) + 1))
    status, _ = _post(base + "/qtech", [("rank", r) for r in ranks])
    assert status == 200
    (rec,) = [r for r in store.read_state("listening") if r["kind"] == "qtech_spearman"]
    assert rec["n"] == len(sample)


def test_unknown_path_is_404(app):
    _, _, base, _ = app
    assert _get(base + "/nope")[0] == 404


def test_cross_origin_post_and_foreign_host_are_rejected(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    pid = by_name(entries)["cal-near"].profile_id
    form = {"profile_id": pid, "decision": "pass"}
    status, _ = _post(base + "/gate0/decide", form, {"Origin": "http://evil.example"})
    assert status == 403
    port = base.rsplit(":", 1)[1]
    assert _get(base + "/", {"Host": f"evil.example:{port}"})[0] == 403  # DNS rebinding
    assert pipeline.gate0_decisions(store) == {}
    status, _ = _post(base + "/gate0/decide", form, {"Origin": base})
    assert status == 200
    assert pipeline.gate0_decisions(store) == {pid: "pass"}


def test_bad_blind_audio_index_is_400(app, monkeypatch):
    store, _, base, tmp_path = app
    _make_blind(store, tmp_path, monkeypatch)
    assert _get(f"{base}/blind-audio?method=baseline&trial=99&option=0")[0] == 400
    assert _get(f"{base}/blind-audio?method=baseline&trial=0&option=x")[0] == 400


def _make_blind(store, tmp_path, monkeypatch, seed=2):
    _configure_audio(store, tmp_path)
    lb = recommend.load_library(store, W)
    for g in lb.ids[:2]:
        if g not in [x.profile_id for x in archetypes.get(store, "Blues_EoB_Vocal").goldens]:
            archetypes.set_golden(store, "Blues_EoB_Vocal", g)
    monkeypatch.setattr(
        recommend,
        "hidden_golden",
        lambda lb, g: {m: {"trials": 10, "hits": 10, "rate": 1.0} for m in recommend.METHODS},
    )
    return verify.blind_make(store, "baseline", seed, W)


def test_blind_audio_is_409_after_reference_ir_changed(app, monkeypatch):
    store, _, base, tmp_path = app
    _make_blind(store, tmp_path, monkeypatch)
    other = tmp_path / "ir2.wav"
    sf.write(other, np.r_[0.5, np.zeros(99)].astype(np.float32), 48000)
    render.set_reference_ir(store, other)
    status, _, body = _get(f"{base}/blind-audio?method=baseline&trial=0&option=0")
    assert status == 409
    assert "기준 IR" in body.decode()
    assert store.read_state("listening") is None  # 재생 기록도 남지 않았다


def test_qtech_audio_is_409_after_reference_ir_changed(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    verify.qtech_sample(store, seed=1)
    other = tmp_path / "ir2.wav"
    sf.write(other, np.r_[0.5, np.zeros(99)].astype(np.float32), 48000)
    render.set_reference_ir(store, other)
    status, _, body = _get(f"{base}/qtech-audio?index=0")
    assert status == 409
    assert "기준 IR" in body.decode()


def test_malformed_content_length_is_400(app):
    conn = http.client.HTTPConnection("127.0.0.1", int(app[2].rsplit(":", 1)[1]))
    conn.putrequest("POST", "/golden")
    conn.putheader("Content-Length", "abc")
    conn.endheaders()
    resp = conn.getresponse()
    assert (resp.status, "Content-Length" in resp.read().decode()) == (400, True)
    conn.close()


def test_archetype_link_is_url_encoded(app):
    store, _, base, _ = app
    archetypes.add(store, "A B&C", "x")
    html = _get(base + "/archetypes")[2].decode()
    assert '<a href="/recommend?archetype=A%20B%26C">A B&amp;C</a>' in html


def test_new_blind_set_resets_answers(app, monkeypatch):
    store, _, base, tmp_path = app
    ts = _make_blind(store, tmp_path, monkeypatch)
    for i in range(3):
        _post(base + "/blind", {"method": "baseline", "trial": i, "choice": 0})
    ts2 = _make_blind(store, tmp_path, monkeypatch, seed=3)  # 새 시행 → 답 초기화
    assert verify.blind_answers(store, "baseline") == []
    html = _get(base + "/blind?method=baseline")[2].decode()
    assert "시행 1/10" in html
    for i in range(10):
        _post(base + "/blind", {"method": "baseline", "trial": i, "choice": 1})
    assert verify.blind_answers(store, "baseline") == [t.options[1] for t in ts2.trials]
    assert ts != ts2
