"""로컬 화면(계획 3.9): 127.0.0.1 바인드, 순위표·Gate 0 결정·골든 지정·추천·블라인드·Q_tech 청취."""

import hashlib
import http.client
import re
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


def _write_clip(store, name, step=7):
    path = store.root / "di" / f"{name}.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, (0.3 * np.sin(np.arange(48000) / step)).astype(np.float32), 48000)
    return path


def _srcs(html):
    return re.findall(r'<audio [^>]*src="([^"]*)"', html)


def _options(html):
    return re.findall(r'<option value="([^"]*)"( selected)?>', html)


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


# --- DI 클립 고르기 ---


def test_audio_plays_the_chosen_clip_and_logs_its_sha(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    riff = _write_clip(store, "riff")
    e = by_name(entries)["cal-near"]
    status, ctype, body = _get(f"{base}/audio/{e.profile_id}?di=riff")
    want = render.render(e.path, 1.0, store, clip="riff").path.read_bytes()
    assert (status, ctype, body == want) == (200, "audio/wav", True)
    plays = [r for r in store.read_state("listening") if r["kind"] == "play"]
    assert [(r["profile_id"], r["di_sha256"]) for r in plays] == [
        (e.profile_id, hashlib.sha256(riff.read_bytes()).hexdigest())
    ]


# "../../ir"는 경로를 이어 붙이면 tmp/ir.wav(실제 파일)에 닿는다 — 목록 조회만 해야 한다
@pytest.mark.parametrize("name", ["nope", "../../ir", "riff.wav"])
def test_audio_with_an_unknown_clip_is_404(app, name):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    pid = by_name(entries)["cal-near"].profile_id
    status, _, body = _get(f"{base}/audio/{pid}?di={urllib.parse.quote(name, safe='')}")
    assert (status, "없는 DI 클립" in body.decode()) == (404, True)
    assert store.read_state("listening") is None


@pytest.mark.parametrize("page", ["/gate0", "/archetypes"])
def test_pages_offer_every_clip_and_apply_the_choice_to_every_player(app, page):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)  # 기본 클립 이름 = "di"
    _write_clip(store, "riff")
    profiles = pipeline.list_profiles(store)
    judg = pipeline.gate0_judgments(store, profiles)
    pids = (
        [p.profile_id for p in profiles if p.profile_id in judg]
        if page == "/gate0"
        else recommend.load_library(store, W).ids
    )
    if page == "/gate0":
        pids = [p for p in pids if judg[p].verdict == "needs_review"]
    assert len(pids) >= 1
    for chosen, url in (("di", base + page), ("riff", f"{base}{page}?di=riff")):
        html = _get(url)[2].decode()
        assert _options(html) == [(n, " selected" if n == chosen else "") for n in ("di", "riff")]
        assert _srcs(html) == [f"/audio/{pid}?di={chosen}" for pid in pids]
        assert re.findall(r'name="di" value="([^"]*)"', html) == [chosen] * len(pids)


def test_nav_and_post_links_keep_the_chosen_clip(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    nav = re.findall(r"<nav>(.*)</nav>", _get(f"{base}/gate0?di=riff")[2].decode())[0]
    assert nav.count("di=riff") == len(web.NAV)
    pid = by_name(entries)["cal-near"].profile_id
    form = {"profile_id": pid, "decision": "pass", "di": "riff"}
    status, body = _post(base + "/gate0/decide", form)
    assert (status, 'href="/gate0?di=riff"' in body) == (200, True)
    lb = recommend.load_library(store, W)
    form = {"archetype": "Clean_Glassy_Funk", "profile_id": lb.ids[0], "di": "riff"}
    status, body = _post(base + "/golden", form)
    assert (status, 'href="/archetypes?di=riff"' in body) == (200, True)


def test_clip_names_are_escaped_in_html_and_urls(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    name = 'a&b"c'
    _write_clip(store, name)
    html = _get(f"{base}/archetypes?di={urllib.parse.quote(name, safe='')}")[2].decode()
    assert ("a&amp;b&quot;c", " selected") in _options(html)
    lb = recommend.load_library(store, W)
    assert f'src="/audio/{lb.ids[0]}?di=a%26b%22c"' in html
    assert html.count('<input type="hidden" name="di" value="a&amp;b&quot;c">') == len(lb.ids)


def test_blind_plays_the_chosen_clip_for_x_and_every_option(app, monkeypatch):
    store, _, base, tmp_path = app
    ts = _make_blind(store, tmp_path, monkeypatch)
    _write_clip(store, "late")  # 시행을 만든 뒤 추가한 클립
    html = _get(f"{base}/blind?method=baseline&di=late")[2].decode()
    q = "/blind-audio?method=baseline&amp;trial=0&amp;option="
    assert _srcs(html) == [f"{q}{o}&amp;di=late" for o in ("golden", 0, 1, 2)]
    for k, pid in enumerate(ts.trials[0].options):
        got = _get(f"{base}/blind-audio?method=baseline&trial=0&option={k}&di=late")
        assert got == _get(f"{base}/audio/{pid}?di=late")
    got = _get(f"{base}/blind-audio?method=baseline&trial=0&option=golden&di=late")
    assert got == _get(f"{base}/audio/{ts.trials[0].golden}?di=late")
    assert got != _get(f"{base}/audio/{ts.trials[0].golden}")  # 기본 클립과는 다른 소리
    form = {"method": "baseline", "trial": 0, "choice": 0, "di": "late"}
    status, body = _post(base + "/blind", form)
    assert (status, 'href="/blind?method=baseline&amp;di=late"' in body) == (200, True)
    assert verify.blind_answers(store, "baseline") == [ts.trials[0].options[0]]


def test_blind_audio_refuses_a_recorded_clip_changed_after_the_trials(app, monkeypatch):
    store, _, base, tmp_path = app
    _write_clip(store, "riff")
    _make_blind(store, tmp_path, monkeypatch)
    _write_clip(store, "riff", step=3)  # 시행에 기록된 클립의 내용이 바뀌었다
    status, _, body = _get(f"{base}/blind-audio?method=baseline&trial=0&option=0&di=riff")
    assert (status, "DI 클립 'riff'" in body.decode()) == (409, True)
    assert store.read_state("listening") is None


def test_qtech_clip_switch_keeps_the_typed_ranks(app):
    store, _, base, tmp = app
    _configure_audio(store, tmp)
    _write_clip(store, "riff")
    sample = verify.qtech_sample(store, seed=1)
    typed = [str(len(sample) - k) for k in range(len(sample))]
    typed[1:4] = ["", "-1", "1.5"]  # 비운 칸·잘못 친 값도 친 그대로 제자리를 지킨다
    query = urllib.parse.urlencode([("di", "riff"), *[("rank", r) for r in typed]])
    html = _get(f"{base}/qtech?{query}")[2].decode()
    assert re.findall(r'name="rank"[^>]*value="([^"]*)"', html) == typed
    # Enter는 첫 제출 버튼을 누른다 — 순위 제출이 클립 적용보다 앞에 있어야 한다
    assert html.index("<button>제출</button>") < html.index('formmethod="get"')
    assert _srcs(html) == [f"/qtech-audio?index={k}&amp;di=riff" for k in range(len(sample))]
    assert re.findall(r"<button [^>]*formmethod=\"get\"[^>]*>", html) == [
        '<button formmethod="get" formnovalidate>'
    ]


@pytest.mark.parametrize("ranks", [["1"], ["1"] * 16], ids=["too-few", "too-many"])
def test_qtech_page_rejects_a_wrong_number_of_typed_ranks(app, ranks):
    store, _, base, tmp = app
    _configure_audio(store, tmp)
    assert len(verify.qtech_sample(store, seed=1)) == 15
    query = urllib.parse.urlencode([("rank", r) for r in ranks])
    assert _get(f"{base}/qtech?{query}")[0] == 400


@pytest.mark.parametrize("path", ["/gate0/decide", "/golden", "/qtech"])
def test_post_with_an_unknown_clip_saves_nothing(app, path):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    pid = by_name(entries)["cal-near"].profile_id
    lb = recommend.load_library(store, W)
    sample = verify.qtech_sample(store, seed=1)
    forms = {
        "/gate0/decide": {"profile_id": pid, "decision": "pass", "di": "nope"},
        "/golden": {"archetype": "Clean_Glassy_Funk", "profile_id": lb.ids[0], "di": "nope"},
        "/qtech": [("di", "nope"), *[("rank", r) for r in range(1, len(sample) + 1)]],
    }
    assert _post(base + path, forms[path])[0] == 404
    assert pipeline.gate0_decisions(store) == {}
    assert archetypes.get(store, "Clean_Glassy_Funk").goldens == []
    assert store.read_state("listening") is None


def test_picker_without_a_default_clip_selects_nothing(app):
    store, _, base, tmp_path = app
    ir = tmp_path / "ir.wav"
    sf.write(ir, np.r_[1.0, np.zeros(99)].astype(np.float32), 48000)
    render.set_reference_ir(store, ir)
    _write_clip(store, "riff")  # set-di 없이 라이브러리 클립만 있다
    html = _get(base + "/archetypes")[2].decode()
    assert _options(html) == [("", " selected"), ("riff", "")]


def test_unreadable_clip_is_409_with_its_name(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    (store.root / "di" / "junk.wav").write_bytes(b"not audio")
    pid = by_name(entries)["cal-near"].profile_id
    status, _, body = _get(f"{base}/audio/{pid}?di=junk")
    assert (status, "junk.wav" in body.decode()) == (409, True)
    assert store.read_state("listening") is None


def test_play_is_logged_only_after_the_wav_was_read(app, monkeypatch):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    real = render.render

    def vanished(*a, **kw):
        rec = real(*a, **kw)
        rec.path.unlink()
        return rec

    monkeypatch.setattr(render, "render", vanished)
    status, _, _ = _get(f"{base}/audio/{by_name(entries)['cal-near'].profile_id}")
    assert status == 409
    assert store.read_state("listening") is None


# --- 화면 모양·내비 ---

NAV_NAMES = [
    ("/", "프로파일"),
    ("/gate0", "Gate 0 확인"),
    ("/archetypes", "아키타입·골든"),
    ("/blind?method=baseline", "블라인드 · 기준선"),
    ("/blind?method=high_dim", "블라인드 · 고차원"),
    ("/qtech", "Q_tech 청취"),
]


def _nav(html):
    return re.findall(r'<a href="([^"]*)">([^<]*)</a>', re.findall(r"<nav>(.*)</nav>", html)[0])


def test_nav_shows_names_and_keeps_the_urls_and_the_clip(app):
    store, _, base, tmp_path = app
    assert _nav(_get(base + "/")[2].decode()) == NAV_NAMES  # 기본 클립 미설정 — di 없음
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    want = [(f"{u}{'&amp;' if '?' in u else '?'}di=riff", name) for u, name in NAV_NAMES]
    assert _nav(_get(f"{base}/gate0?di=riff")[2].decode()) == want


def test_page_is_one_offline_file_with_a_shared_stylesheet(app):
    store, _, base, _ = app
    html = _get(base + "/gate0")[2].decode()
    (css,) = re.findall(r"<style>(.*?)</style>", html, re.S)
    for rule in (
        "max-width:960px;margin:0 auto",  # 가운데 정렬된 본문 폭
        "font-family:system-ui",
        "@media (prefers-color-scheme:dark)",
        ":focus-visible{outline:",
        "}audio{width:280px",  # 재생기 폭 고정
        "td audio{width:220px;max-width:none}",  # 표 안에서도 찌그러지지 않는다
        "tr:nth-child(odd) td{background:",  # 줄무늬
        ".rows>li{display:flex;flex-wrap:wrap",  # 좁은 폭에서 줄바꿈되는 행
        "button[value=pass]{",
        "button[value=cab]{",
    ):
        assert css.count(rule) == 1, rule
    assert re.findall(r"<link|<script|@import|url\(|https?://", html) == []  # 외부 자원 없음
    # pass와 cab은 모양(채움·점선 테두리)이 다르고, 글자는 그대로다
    assert re.findall(r"button\[value=(pass|cab)\]\{([^}]*)\}", css) == [
        ("pass", "background:var(--accent);border-color:var(--accent);color:var(--on-accent)"),
        ("cab", "background:transparent;border:2px dashed var(--accent);color:var(--accent)"),
    ]
    n_review = sum(
        d.verdict == "needs_review"
        for d in pipeline.gate0_judgments(store, pipeline.list_profiles(store)).values()
    )
    assert (
        re.findall(r'<button name="decision" value="(\w+)">([^<]*)</button>', html)
        == [
            ("pass", "앰프 전용(pass)"),
            ("cab", "캐비넷 포함(cab)"),
        ]
        * n_review
    )


def test_list_items_are_rows_on_every_listening_page(app, monkeypatch):
    store, _, base, tmp_path = app
    _make_blind(store, tmp_path, monkeypatch)
    sample = verify.qtech_sample(store, seed=1)
    pages = {
        page: _get(base + page)[2].decode()
        for page in ("/gate0", "/archetypes", "/blind?method=baseline", "/qtech")
    }
    # 좁은 폭에서 '순위'와 입력 칸이 따로 줄바꿈되지 않는다
    assert pages["/qtech"].count('<label>순위 <input type="number"') == len(sample)
    lists = {page: re.findall(r"<(ul|ol)([^>]*)>", html) for page, html in pages.items()}
    assert lists == {
        "/gate0": [("ul", ' class="rows"')],
        "/archetypes": [("ul", ""), ("ul", ' class="rows"')],  # 아키타입 목록, 후보 행
        "/blind?method=baseline": [("ol", ' class="rows"')],
        "/qtech": [("ol", ' class="rows"')],
    }


# --- 장비 표시 ---


@pytest.mark.parametrize(
    ("meta", "want"),
    [
        ({}, ""),
        ({"gear_type": "amp", "loudness": -20.0}, ""),  # 보여 줄 키가 없다
        (dict.fromkeys(("gear_make", "gear_model", "tone_type", "gain"), "T3K-Null"), ""),
        ({"gear_make": None, "gear_model": "", "tone_type": None, "gain": None}, ""),
        (
            {"gear_make": "Fender", "gear_model": "Twin", "tone_type": "clean", "gain": 0.3456},
            "Fender Twin · clean · gain 0.35",
        ),
        ({"gear_make": "Dumble", "gear_model": "Dumble"}, "Dumble"),  # 같으면 한 번만
        ({"gear_make": "T3K-Null", "gear_model": "JCM800", "gain": 5}, "JCM800 · gain 5.00"),
        ({"gear_make": "Marshall", "tone_type": "crunch", "gain": True}, "Marshall · crunch"),
        ({"gear_make": "A&B", "gear_model": "<x>"}, "A&amp;B &lt;x&gt;"),  # 받은 파일의 글자다
    ],
)
def test_gear_label(meta, want):
    assert web._gear(meta) == (f' <small class="gear">{want}</small>' if want else "")


def _gear_of(entry):
    return f"Acme {entry.spec.tone} · gain {(entry.index % 10) / 10:.2f}"


def _texts(html, tag):
    """`<tag>` 안에서 태그를 걷어 낸, 화면에 보이는 글자."""
    inner = re.findall(rf"<{tag}[^>]*>(.*?)</{tag}>", html, re.S)
    return [" ".join(re.sub(r"<[^>]+>", " ", x).split()) for x in inner]


GEAR = r' <small class="gear">([^<]*)</small>'


def test_pages_show_the_gear_of_every_capture(app, monkeypatch):
    store, entries, base, tmp_path = app
    _make_blind(store, tmp_path, monkeypatch)  # Blues_EoB_Vocal 골든 2개
    by_id = {e.profile_id: e for e in entries}
    html = _get(base + "/")[2].decode()
    assert sorted(re.findall(rf"<td>([^<]*){GEAR}</td>", html)) == sorted(
        (f"{e.spec.tone}/{e.path.name}", _gear_of(e)) for e in entries
    )
    judg = pipeline.gate0_judgments(store, pipeline.list_profiles(store))
    review = [p for p in pipeline.list_profiles(store) if p.profile_id in judg]
    review = [p for p in review if judg[p.profile_id].verdict == "needs_review"]
    html = _get(base + "/gate0")[2].decode()
    assert re.findall(rf'<span class="desc">([^<]*){GEAR} 라벨 ', html) == [
        (p.path.name, _gear_of(by_id[p.profile_id])) for p in review
    ]
    lb = recommend.load_library(store, W)
    html = _get(base + "/archetypes")[2].decode()
    assert re.findall(rf'<span class="desc">(\w+){GEAR} Q_tech ', html) == [
        (pid[:12], _gear_of(by_id[pid])) for pid in lb.ids
    ]
    html = _get(base + "/recommend?archetype=Blues_EoB_Vocal")[2].decode()
    want = recommend.recommend(store, "Blues_EoB_Vocal", W)
    assert re.findall(rf'data-profile="(\w+)"><td>\d+</td><td>(\w+){GEAR}</td>', html) == [
        (r.profile_id, r.profile_id[:12], _gear_of(by_id[r.profile_id]))
        for m in recommend.METHODS
        for r in want["methods"][m]["top5"]
    ]


def test_blind_and_qtech_pages_show_no_gear(app, monkeypatch):
    store, entries, base, tmp_path = app
    _make_blind(store, tmp_path, monkeypatch)
    sample = verify.qtech_sample(store, seed=1)
    # 같은 픽스처의 /archetypes에는 장비명이 실제로 나온다 — 아래 단언이 빈말이 아니다
    shown = re.findall(r"Acme \w+", _get(base + "/archetypes")[2].decode())
    assert len(shown) == len(recommend.load_library(store, W).ids)
    blind = _get(base + "/blind?method=baseline")[2].decode()
    assert _texts(blind, "li") == ["보기 A", "보기 B", "보기 C"]
    assert _texts(blind, "p")[-1] == "X"
    qtech = _get(base + "/qtech")[2].decode()
    assert _texts(qtech, "li") == [f"보기 {k + 1} 순위" for k in range(len(sample))]
    for html in (blind, qtech):
        assert re.findall(r"Acme|<small", html) == []
