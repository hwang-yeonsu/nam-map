"""로컬 화면(계획 3.9): 127.0.0.1 바인드, 순위표·Gate 0 결정·골든 지정·추천·블라인드."""

import hashlib
import html as html_lib
import http.client
import io
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
import pyloudnorm as pyln
import pytest
import soundfile as sf
from fixtures import a2_dict, write_nam
from pipeline_fixtures import (
    build_library,
    by_name,
    set_features,
    set_qtech_raw,
    write_gate0_thresholds,
)
from scipy.signal import fftconvolve

from nam_map import (
    archetypes,
    dsp,
    features,
    pipeline,
    qtech,
    ranking,
    recommend,
    render,
    runner,
    verify,
    web,
)
from nam_map.nam_file import read_nam
from nam_map.store import Store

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


def test_index_shows_why_a_defect_capture_is_left_out(app):
    store, entries, base, _ = app
    bad = recommend.load_library(store, W).ids[0]
    line = qtech.FAIL_LINE
    set_qtech_raw(store, bad, asr_db=line["asr_db"], ring_peak_db=line["ring_peak_db"])
    html = _get(base + "/")[2].decode()
    reasons = dict(
        re.findall(
            r'<tr data-status="[^"]*"><td>([^<]*) <small[^>]*>[^<]*</small></td>'
            r"<td>[^<]*</td><td>([^<]*)</td>",
            html,
        )
    )
    want = {f"{e.spec.tone}/{e.path.name}": "" for e in entries}
    want.update(
        {
            f"{e.spec.tone}/{e.path.name}": reason
            for e, reason in (
                (by_name(entries)["pedal"], "gear_type=pedal"),
                (next(e for e in entries if e.profile_id == bad), "결함: asr_db, ring_peak_db"),
            )
        }
    )
    assert reasons == want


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


def test_unknown_path_is_404(app):
    _, _, base, _ = app
    assert _get(base + "/nope")[0] == 404


def test_removed_qtech_listening_routes_are_404(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    got = [_get(base + "/qtech")[0], _get(base + "/qtech-audio?index=0")[0]]
    got.append(_post(base + "/qtech", [("rank", 1)])[0])
    assert got == [404, 404, 404]
    assert store.read_state("listening") is None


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


def test_malformed_content_length_is_400(app):
    conn = http.client.HTTPConnection("127.0.0.1", int(app[2].rsplit(":", 1)[1]))
    conn.putrequest("POST", "/golden")
    conn.putheader("Content-Length", "abc")
    conn.endheaders()
    resp = conn.getresponse()
    assert (resp.status, "Content-Length" in resp.read().decode()) == (400, True)
    conn.close()


def test_archetype_names_are_escaped_in_the_list_and_url_encoded_in_tab_links(app):
    store, _, base, _ = app
    archetypes.add(store, "A B&C", "x<y")
    html = _get(base + "/archetypes")[2].decode()
    assert "<li>A B&amp;C — x&lt;y (골든 0)</li>" in html  # 태그가 없으면 탭 없이 목록만 있다
    pid = recommend.load_library(store, W).ids[0]
    store.write_state("tags", {pid: {"label": "one", "tags": [_tag("A B&C", "계열")]}})
    html = _get(base + ALL_TAB)[2].decode()
    assert '<a href="/archetypes?archetype=A%20B%26C">A B&amp;C (1)</a>' in html
    html = _get(base + "/archetypes?archetype=A%20B%26C")[2].decode()
    assert ("<h2>A B&amp;C 후보 (1)</h2>" in html, "<b>A B&amp;C (1)</b>" in html) == (True, True)
    assert '<input type="hidden" name="archetype" value="A B&amp;C">' in html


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
    back = 'href="/archetypes?archetype=Clean_Glassy_Funk&amp;di=riff"'
    assert (status, back in body) == (200, True)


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


@pytest.mark.parametrize("path", ["/gate0/decide", "/golden"])
def test_post_with_an_unknown_clip_saves_nothing(app, path):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    pid = by_name(entries)["cal-near"].profile_id
    lb = recommend.load_library(store, W)
    forms = {
        "/gate0/decide": {"profile_id": pid, "decision": "pass", "di": "nope"},
        "/golden": {"archetype": "Clean_Glassy_Funk", "profile_id": lb.ids[0], "di": "nope"},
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
    ("/guide", "안내"),
    ("/", "프로파일"),
    ("/gate0", "Gate 0 확인"),
    ("/archetypes", "추천·골든"),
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
    pages = {
        page: _get(base + page)[2].decode()
        for page in ("/gate0", "/archetypes", "/blind?method=baseline")
    }
    # 어느 청취 화면이든 '소리는 기준 IR을 거친다'는 안내가 한 번, 첫 재생기보다 앞에 나온다
    note = f'<p class="note">{IR_NOTE}</p>'
    assert {page: html.count(note) for page, html in pages.items()} == dict.fromkeys(pages, 1)
    assert [html.index(note) < html.index("<audio") for html in pages.values()] == [True] * 3
    lists = {page: re.findall(r"<(ul|ol)([^>]*)>", html) for page, html in pages.items()}
    assert lists == {
        "/gate0": [("ul", ' class="rows"')],
        "/archetypes": [("ul", ""), ("ul", ' class="rows"')],  # 아키타입 목록, 후보 행
        "/blind?method=baseline": [("ol", ' class="rows"')],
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


def test_blind_page_shows_no_gear(app, monkeypatch):
    store, entries, base, tmp_path = app
    _make_blind(store, tmp_path, monkeypatch)
    # 같은 픽스처의 /archetypes에는 장비명이 실제로 나온다 — 아래 단언이 빈말이 아니다
    shown = re.findall(r"Acme \w+", _get(base + "/archetypes")[2].decode())
    assert len(shown) == len(recommend.load_library(store, W).ids)
    blind = _get(base + "/blind?method=baseline")[2].decode()
    assert _texts(blind, "li") == ["보기 A", "보기 B", "보기 C"]
    assert _texts(blind, "p")[-1] == "X"
    assert re.findall(r"Acme|<small", blind) == []


# --- Gate 0 기준 예시 ---

REF_META = {
    "amp": [
        ("a_plexi.nam", {"gear_make": "Marshall", "gear_model": "Plexi", "gain": 0.6}),
        ("b_null.nam", {"gear_make": "T3K-Null", "gear_model": "T3K-Null"}),
    ],
    "amp_cab": [("twin.nam", {"gear_make": "Fender", "gear_model": "Twin 2x12", "gain": 0.25})],
}
REF_CAB = "앰프 전용 캡처 + 캐비넷 IR(합성)"
IR_NOTE = "이 화면의 모든 재생은 기준 캐비넷 IR을 한 번 거친 소리다."
# 기준 예시 안내 한 줄: 재생기마다 어떻게 들리는지와 그것이 판단 단서라는 것
REF_NOTES = [
    "앰프 전용 캡처는 보통의 앰프 소리다. 풀 리그 캡처와 합성은 캐비넷이 두 번 걸려 먹먹하다 — "
    "이 먹먹함이 판단 단서다.",
]
# '확인 필요' 설명: 무엇을 확인하는지와 저장 방식 → 두 버튼의 뜻 → 수치 읽는 법
REVIEW_HELP = [
    "엔진이 캐비넷 포함 여부를 정하지 못한 캡처다. 듣고 누르면 바로 저장된다.",
    "기울기가 가파를수록(더 큰 음수), 켑스트럼이 클수록 캐비넷일 가능성이 크다.",
]
REVIEW_BUTTONS = {
    "앰프 전용(pass)": "캐비넷 없음. 점수·추천 대상에 넣는다.",
    "캐비넷 포함(cab)": "캐비넷 있음. 대상에서 뺀다.",
}


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_refs(store, kinds=("amp", "amp_cab"), cab_ir=True, metas=REF_META):
    """`<root>/gate0_reference/`에 합성 예시를 쓴다. (종류, 이름) → 경로."""
    root = store.root / "gate0_reference"
    paths = {}
    for kind in kinds:
        for k, (name, meta) in enumerate(metas[kind]):
            seed = 900 + 10 * len(kind) + k
            paths[kind, name] = write_nam(root, a2_dict(meta, seed=seed), tone_id=kind, name=name)
    if cab_ir:  # 이름순 첫 파일(a_cab)만 쓴다. 여러 탭이라 소리가 달라진다
        (root / "cab_ir").mkdir(parents=True)
        for name, taps in (("b_other.wav", [1.0]), ("a_cab.wav", [0.5, 0.3, -0.2, 0.1])):
            paths["cab_ir", name] = root / "cab_ir" / name
            sf.write(paths["cab_ir", name], np.array(taps, dtype=np.float32), 48000)
    return paths


def _review_ids(store):
    profiles = pipeline.list_profiles(store)
    judg = pipeline.gate0_judgments(store, profiles)
    return [
        p.profile_id
        for p in profiles
        if p.profile_id in judg and judg[p.profile_id].verdict == "needs_review"
    ]


def _ref_srcs(kinds, cab_ir, clip):
    want = []
    for kind in kinds:
        for i in range(len(REF_META[kind])):
            cabs = (0, 1) if kind == "amp" and cab_ir else (0,)
            q = f"/gate0-ref-audio?kind={kind}&amp;index={i}&amp;cab="
            want += [f"{q}{cab}&amp;di={clip}" for cab in cabs]
    return want


def _expected_render(nam_path, di_path, *ir_paths):
    """화면의 재생이 내야 할 소리를 픽스처에서 직접 계산한다.

    앰프 → IR들(순서대로) → −18 LUFS 맞춤 → 피크가 0 dBFS를 넘으면 전체를 줄인다.
    """
    nf = read_nam(nam_path, nam_path.parent)
    x, _ = sf.read(di_path, dtype="float32")
    y = runner.run(runner.load_submodel(dict(nf.submodels)[1.0]), x).astype(np.float64)
    for path in ir_paths:
        y = fftconvolve(y, sf.read(path, dtype="float64")[0])
    y *= 10 ** ((render.TARGET_LUFS - pyln.Meter(48000).integrated_loudness(y)) / 20)
    return (y / max(1.0, np.abs(y).max())).astype(np.float32)


@pytest.mark.parametrize(
    "folders",
    [(), ("amp", "amp_cab", "cab_ir"), "cab-ir-only"],
    ids=["no-folder", "empty-folders", "cab-ir-only"],
)
def test_gate0_reference_section_is_omitted_without_examples(app, folders):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    if folders == "cab-ir-only":  # 합성용 IR만 있고 들을 캡처가 없다
        _write_refs(store, kinds=(), cab_ir=True)
        folders = ()
    for name in folders:
        (store.root / "gate0_reference" / name).mkdir(parents=True)
    status, _, body = _get(base + "/gate0")
    html = body.decode()
    assert status == 200
    assert re.findall(r"<h2>([^<]*)</h2>", html) == ["확인 필요"]
    assert _srcs(html) == [f"/audio/{pid}?di=di" for pid in _review_ids(store)]
    # 무엇을 확인하는지와 두 버튼의 뜻이 제목과 목록 사이에 나온다
    help_html = html.split("<h2>확인 필요</h2>")[1].split('<ul class="rows">')[0]
    assert _texts(help_html, "p") == REVIEW_HELP
    assert (
        dict(zip(_texts(help_html, "dt"), _texts(help_html, "dd"), strict=True)) == REVIEW_BUTTONS
    )
    assert list(REVIEW_BUTTONS) == re.findall(r">([^<]*)</button>", html)[-2:]  # 버튼 글자 그대로


@pytest.mark.parametrize(
    ("kinds", "cab_ir"),
    [
        (("amp", "amp_cab"), True),
        (("amp", "amp_cab"), False),
        (("amp_cab",), True),
        (("amp",), False),
    ],
)
def test_gate0_reference_players_come_before_the_review_items(app, kinds, cab_ir):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    _write_refs(store, kinds, cab_ir)
    review = _review_ids(store)
    html = _get(f"{base}/gate0?di=riff")[2].decode()
    assert re.findall(r"<h2>([^<]*)</h2>", html) == ["기준 예시", "확인 필요"]
    assert _srcs(html) == [
        *_ref_srcs(kinds, cab_ir, "riff"),
        *[f"/audio/{pid}?di=riff" for pid in review],
    ]
    section = html.split("<h2>기준 예시</h2>")[1].split("<h2>확인 필요</h2>")[0]
    assert (_texts(section, "p"), section.count("<table")) == (REF_NOTES, 0)


def test_gate0_reference_section_names_each_example_and_leaves_the_review_list_alone(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    before = _get(base + "/gate0")[2].decode()
    review = _review_ids(store)
    assert before.count('name="profile_id"') == len(review) >= 1
    _write_refs(store)
    html = _get(base + "/gate0")[2].decode()
    # DI 클립 고르기 바로 아래, 확인 필요 항목 위
    assert html.index("클립 적용") < html.index("<h2>기준 예시</h2>") < html.index("<h2>확인 필요")
    section, items = html.split("<h2>기준 예시</h2>")[1].split("<h2>확인 필요</h2>")
    # 안내 한 줄 → 예시 카드
    assert _texts(section, "p") == REF_NOTES
    assert section.index("<p") < section.index('<div class="refs">')
    # 파일 이름마다 카드 하나: 위 칸은 앰프 전용 캡처, 아래 칸은 풀 리그 캡처
    assert _texts(section, "section") == [
        f"a_plexi Marshall Plexi · gain 0.60 앰프 전용 캡처 {REF_CAB} 예시 없음",
        f"b_null 앰프 전용 캡처 {REF_CAB} 예시 없음",  # 장비 표시할 값이 없다
        "twin 예시 없음 Fender Twin 2x12 · gain 0.25 풀 리그 캡처(Amp + Cab)",
    ]
    assert re.findall(r"<(ul|ol)([^>]*)>", html) == [("ul", ' class="rows"')]
    # 예시는 라이브러리 밖이다: 확인 필요 항목·프로파일 표는 그대로
    assert (_review_ids(store), items) == (review, before.split("<h2>확인 필요</h2>")[1])
    assert re.findall(r'name="profile_id" value="(\w+)"', html) == review
    assert re.findall(r'name="di" value="([^"]*)"', html) == ["di"] * len(review)
    assert _get(base + "/")[2].decode().count("<tr data-status=") == len(entries)


def test_gate0_reference_cards_pair_the_two_captures_of_one_amp_by_file_name(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    metas = {
        "amp": [("x.nam", {"gear_model": "X amp"}), ("y.nam", {"gear_model": "Y amp"})],
        "amp_cab": [("y.nam", {"gear_model": "Y rig"}), ("z&co.nam", {"gear_model": "Z rig"})],
    }
    _write_refs(store, metas=metas)
    html = _get(base + "/gate0")[2].decode()
    section = html.split("<h2>기준 예시</h2>")[1].split("<h2>확인 필요</h2>")[0]
    # 이름순이라 두 폴더의 순서가 같다. 파일 이름의 글자는 이스케이프한다
    assert _texts(section, "h3") == ["x", "y", "z&amp;co"]
    assert _texts(section, "section") == [
        f"x X amp 앰프 전용 캡처 {REF_CAB} 예시 없음",
        f"y Y amp 앰프 전용 캡처 {REF_CAB} Y rig 풀 리그 캡처(Amp + Cab)",
        "z&amp;co 예시 없음 Z rig 풀 리그 캡처(Amp + Cab)",
    ]
    q = "/gate0-ref-audio?kind={}&amp;index={}&amp;cab={}&amp;di=di"
    assert _srcs(section) == [
        q.format("amp", 0, 0),  # x
        q.format("amp", 0, 1),
        q.format("amp", 1, 0),  # y: 앰프 전용 두 개, 이어서 같은 이름의 풀 리그
        q.format("amp", 1, 1),
        q.format("amp_cab", 0, 0),
        q.format("amp_cab", 1, 0),  # z
    ]


def test_gate0_reference_audio_plays_plain_and_through_the_extra_cab(app):
    store, _, base, tmp_path = app
    ir_sha = _configure_audio(store, tmp_path)
    ir, di, riff = tmp_path / "ir.wav", tmp_path / "di.wav", _write_clip(store, "riff")
    paths = _write_refs(store)
    amp, twin, cab = (
        paths["amp", "a_plexi.nam"],
        paths["amp_cab", "twin.nam"],
        paths["cab_ir", "a_cab.wav"],
    )
    url = base + "/gate0-ref-audio?"
    responses = [
        _get(url + "kind=amp&index=0&cab=0&di=riff"),
        _get(url + "kind=amp&index=0&cab=1&di=riff"),
        _get(url + "kind=amp_cab&index=0&cab=0"),  # di 없음 → 기본 클립
    ]
    assert [(s, ctype, body[:4]) for s, ctype, body in responses] == [
        (200, "audio/wav", b"RIFF")
    ] * 3
    plain, cabbed, real = (sf.read(io.BytesIO(r[2]), dtype="float32")[0] for r in responses)
    np.testing.assert_allclose(plain, _expected_render(amp, riff, ir), atol=1e-6)
    np.testing.assert_allclose(cabbed, _expected_render(amp, riff, cab, ir), atol=1e-6)
    np.testing.assert_allclose(real, _expected_render(twin, di, ir), atol=1e-6)
    assert len(cabbed) == len(plain) + sf.info(cab).frames - 1
    assert float(np.abs(cabbed[: len(plain)] - plain).max()) > 1e-3  # cab=0과 다른 소리
    assert store.read_state("listening") == [
        {
            "kind": "reference_play",
            "profile_id": _sha(nam),
            "ir_sha256": ir_sha,
            "di_sha256": _sha(clip),
            "extra_ir_sha256": extra,
        }
        for nam, clip, extra in ((amp, riff, None), (amp, riff, _sha(cab)), (twin, di, None))
    ]


@pytest.mark.parametrize(
    ("query", "status", "message"),
    [
        ("kind=nope&index=0&cab=0", 400, "kind는 amp|amp_cab: 'nope'"),
        ("kind=cab_ir&index=0&cab=0", 400, "kind는 amp|amp_cab: 'cab_ir'"),
        # 경로를 이어 붙이면 <root>/di(실제 폴더)에 닿는다 — 정해진 종류만 받는다
        ("kind=..%2Fdi&index=0&cab=0", 400, "kind는 amp|amp_cab: '../di'"),
        ("index=0&cab=0", 400, "kind 필요"),
        ("kind=amp&index=2&cab=0", 400, "범위 밖 인덱스 2 (0~1)"),
        ("kind=amp_cab&index=1&cab=0", 400, "범위 밖 인덱스 1 (0~0)"),
        ("kind=amp&index=-1&cab=0", 400, "index는 0 이상 정수: '-1'"),
        ("kind=amp&cab=0", 400, "index 필요"),
        ("kind=amp&index=0", 400, "cab 필요"),
        ("kind=amp&index=0&cab=2", 400, "cab은 0|1: '2'"),
        ("kind=amp_cab&index=0&cab=1", 400, "cab=1은 kind=amp에서만 된다"),
        ("kind=amp&index=0&cab=0&di=nope", 404, "없는 DI 클립: 'nope'"),
    ],
)
def test_bad_gate0_reference_audio_request_is_an_explicit_error(app, query, status, message):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_refs(store)
    got = _get(f"{base}/gate0-ref-audio?{query}")
    assert (got[0], got[1], got[2].decode()) == (status, "text/plain; charset=utf-8", message)
    assert store.read_state("listening") is None
    assert list((store.root / "render").glob("*")) == []


def test_gate0_reference_cab_play_without_a_cab_ir_is_409(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_refs(store, cab_ir=False)
    (store.root / "gate0_reference" / "cab_ir").mkdir()
    status, _, body = _get(f"{base}/gate0-ref-audio?kind=amp&index=0&cab=1")
    assert (status, "gate0_reference/cab_ir" in body.decode()) == (409, True)
    assert store.read_state("listening") is None


def test_unreadable_gate0_reference_files_are_409_with_their_name(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    paths = _write_refs(store)
    paths["cab_ir", "a_cab.wav"].write_bytes(b"not audio")
    paths["amp_cab", "twin.nam"].write_text("not json")
    html = _get(base + "/gate0")[2].decode()  # 화면은 뜬다 — 읽지 못한 예시는 이름만 보인다
    section = html.split("<h2>기준 예시</h2>")[1].split("<h2>확인 필요</h2>")[0]
    assert _texts(section, "section")[-1] == "twin 예시 없음 풀 리그 캡처(Amp + Cab)"
    status, _, body = _get(f"{base}/gate0-ref-audio?kind=amp&index=0&cab=1")
    assert (status, "a_cab.wav" in body.decode()) == (409, True)
    status, _, body = _get(f"{base}/gate0-ref-audio?kind=amp_cab&index=0&cab=0")
    assert (status, "twin.nam" in body.decode()) == (409, True)
    assert store.read_state("listening") is None


# ---- 추천 탭(/archetypes): 엔진의 요구사항 기준 서열(state/tags.json) ----


def _group_sections(html):
    """`<h2>` 구역들: [(제목, 구역 HTML)]. 아키타입 탭은 '이름 후보 (n)', 전체 탭은 '후보'."""
    parts = re.split(r"<h2>([^<]*)</h2>", html)[1:]
    return list(zip(parts[0::2], parts[1::2], strict=True))


def _tabs(html):
    """탭 줄: [(보이는 글자, 링크 — 지금 보는 탭은 링크가 아니라 "")]. 탭 줄이 없으면 []."""
    row = "".join(re.findall(r'<p class="tabs">(.*?)</p>', html, re.S))
    found = re.findall(r'<(?:b|a href="([^"]*)")>([^<]*)</[ab]>', row)
    return [(text, html_lib.unescape(href)) for href, text in found]


BLUES, CLEAN = "Blues_EoB_Vocal", "Clean_Glassy_Funk"
BLUES_TAB = f"/archetypes?archetype={BLUES}"
CLEAN_TAB = f"/archetypes?archetype={CLEAN}"
ALL_TAB = "/archetypes?all=1"
ORDER_NOTE = "순서는 등급(핵심 &gt; 계열 &gt; 약함)이 먼저, 그다음 점수다."
ROW = rf'<span class="desc">([^<]*){GEAR} ([^<]*) <small class="why">([^<]*)</small></span>'


def _tag(archetype, tier, why="근거"):
    return {"archetype": archetype, "tier": tier, "why": why}


def _mid_sound(db: float) -> np.ndarray:
    """Blues 서명 중 700 Hz~1 kHz 미드만 다른 소리(나머지 항목은 모두 같다)."""
    edges = dsp.erb_band_edges()
    centers = np.sqrt(edges[:-1] * edges[1:])
    v = np.zeros(len(features.NAMES))
    lin = np.zeros(len(centers))
    lin[(centers >= 620) & (centers <= 1000)] = db
    v[features.BLOCKS["lin"]] = lin
    return v


def _defects(store):
    return pipeline.qtech_defects(store, pipeline.list_profiles(store))


def _desc(r):
    """서열 한 줄의 글: 순위·이름·등급·점수(결함 캡처는 순위와 점수가 없다)."""
    head = "순위 없음" if r.rank is None else str(r.rank)
    score = "" if r.fit is None else f" · {r.fit:.1f}점"  # 정렬에 쓴 자릿수 그대로 보인다
    return html_lib.escape(f"{head}. {r.label} — {r.tier}{score}")


def test_archetypes_page_shows_the_engine_ranking_one_archetype_per_tab(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    by_id = {e.profile_id: e for e in entries}
    lb = recommend.load_library(store, W)
    a, b = lb.ids[1], lb.ids[0]
    set_features(store, a, _mid_sound(2.0))
    set_features(store, b, _mid_sound(1.0))
    store.write_state(
        "tags",
        {
            a: {"label": "ODS <edge>", "tags": [_tag(BLUES, "계열", "Dumble & co")]},
            b: {"label": "SSS drive", "tags": [_tag(BLUES, "계열"), _tag(CLEAN, "약함")]},
        },
    )
    want = ranking.rank(store, BLUES, _defects(store))
    assert [r.profile_id for r in want.rows] == [
        a,
        b,
    ]  # 미드가 큰 쪽이 위(서열 자체는 test_ranking)
    # 탭을 고르지 않으면 첫 아키타입이다
    names = [x.name for x in archetypes.load(store)]
    shown = {"/archetypes": CLEAN_TAB, BLUES_TAB: BLUES_TAB, CLEAN_TAB: CLEAN_TAB, ALL_TAB: ALL_TAB}
    pages = {url: _get(base + url)[2].decode() for url in shown}
    assert {url: [title for title, _ in _group_sections(html)] for url, html in pages.items()} == {
        "/archetypes": [f"{names[0]} 후보 (1)"],
        BLUES_TAB: [f"{BLUES} 후보 (2)"],
        CLEAN_TAB: [f"{CLEAN} 후보 (1)"],
        ALL_TAB: ["후보"],
    }
    # 탭 줄: 아키타입 전부와 '전체'. 지금 보는 탭만 링크가 아니다
    counts = ranking.counts(store, _defects(store))
    tabs = [(f"{n} ({counts[n]})", f"/archetypes?archetype={n}") for n in names]
    tabs.append((f"전체 ({len(lb.ids)})", ALL_TAB))
    assert {url: _tabs(html) for url, html in pages.items()} == {
        url: [(text, "" if tab == shown[url] else tab + "&di=di") for text, tab in tabs]
        for url in pages
    }
    # 탭 화면이 추천이다: 위쪽의 아키타입 목록과 /recommend 링크는 없다
    assert [html.count("/recommend") + html.count("<ul>") for html in pages.values()] == [0] * 4
    bodies = {url: _group_sections(html)[0][1] for url, html in pages.items()}
    blues, full = bodies[BLUES_TAB], bodies[ALL_TAB]
    # 아키타입 설명·골든 수 → 순서 규칙 → 점수의 뜻. 한 줄에 한 사실
    described = html_lib.escape(archetypes.get(store, BLUES).description)
    assert _texts(blues, "p") == [
        f"{described} · 골든 0개",
        ORDER_NOTE,
        f"점수는 {' · '.join(want.terms)}의 후보 내 백분위 평균이다. 귀로 확인하지 않았다.",
    ]
    # 서열 줄: 순위·이름·등급·점수, 장비, Q_tech, 등급의 근거
    assert re.findall(ROW, blues) == [
        (
            _desc(r),
            _gear_of(by_id[r.profile_id]),
            f"Q_tech {lb.q[lb.ids.index(r.profile_id)]:.1f}",
            w,
        )
        for r, w in zip(want.rows, ["Dumble &amp; co", "근거"], strict=True)
    ]
    assert _srcs(blues) == [f"/audio/{a}?di=di", f"/audio/{b}?di=di"]
    assert re.findall(r'name="(profile_id|archetype)" value="([^"]*)"', blues) == [
        ("profile_id", a),
        ("archetype", BLUES),
        ("profile_id", b),
        ("archetype", BLUES),
    ]
    assert (blues.count("<select"), blues.count("<button>골든 지정</button>")) == (0, 2)
    # 전체 탭은 라이브러리 전부를 아키타입 고르는 칸과 함께 보여 준다
    assert _srcs(full) == [f"/audio/{pid}?di=di" for pid in lb.ids]
    assert (full.count("<select"), full.count("<button>골든 지정</button>")) == (len(lb.ids),) * 2


def test_a_golden_stays_in_the_ranking_as_a_mark_and_its_rank_is_shown(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    a, b = recommend.load_library(store, W).ids[:2]
    set_features(store, a, _mid_sound(2.0))
    set_features(store, b, _mid_sound(1.0))
    tags = {p: {"label": p[:4], "tags": [_tag(BLUES, "계열")]} for p in (a, b)}
    store.write_state("tags", tags)
    assert _post(base + "/golden", {"archetype": BLUES, "profile_id": b})[0] == 200
    assert [g.profile_id for g in archetypes.get(store, BLUES).goldens] == [b]
    ((title, blues),) = _group_sections(_get(base + BLUES_TAB)[2].decode())
    rows = re.findall(r"<li>(.*?)</li>", blues, re.S)
    # 골든은 목록에서 빠지지 않는다: 같은 자리에 남고 버튼 자리에 표시만 붙는다
    assert (title, _srcs(blues)) == (
        f"{BLUES} 후보 (2)",
        [f"/audio/{a}?di=di", f"/audio/{b}?di=di"],
    )
    assert [("골든으로 지정됨" in r, "<button>골든 지정</button>" in r) for r in rows] == [
        (False, True),
        (True, False),
    ]
    want = ranking.rank(store, BLUES, _defects(store))
    ranks = [r.rank for r in want.rows if r.golden]
    assert ranks == [2]
    notes = _texts(blues, "p")
    assert (notes[0].endswith(" · 골든 1개"), notes[-1]) == (True, "골든의 순위: 2")
    # 태그가 없는 캡처도 '전체' 탭에서 골든이 될 수 있다 — 서열에는 없으니 그 수를 알린다
    untagged = recommend.load_library(store, W).ids[2]
    assert _post(base + "/golden", {"archetype": BLUES, "profile_id": untagged})[0] == 200
    ((_, blues),) = _group_sections(_get(base + BLUES_TAB)[2].decode())
    notes = _texts(blues, "p")
    assert (notes[0].endswith(" · 골든 2개"), notes[-2:]) == (
        True,
        ["골든의 순위: 2", "서열에 없는 골든 1개(이 아키타입의 태그가 없다)."],
    )
    assert _srcs(blues) == [f"/audio/{a}?di=di", f"/audio/{b}?di=di"]


def test_ranking_tab_lists_a_defect_capture_last_with_its_reason_and_no_button(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    ok, bad = recommend.load_library(store, W).ids[:2]
    set_qtech_raw(store, bad, tail_dropout_ratio=qtech.FAIL_LINE["tail_dropout_ratio"])
    tags = {
        p: {"label": name, "tags": [_tag(BLUES, "핵심")]} for p, name in ((bad, "bad"), (ok, "ok"))
    }
    store.write_state("tags", tags)
    status, _, body = _get(base + BLUES_TAB)
    assert status == 200  # 결함 후보 하나 때문에 화면 전체가 막히지 않는다
    ((_, blues),) = _group_sections(body.decode())
    want = ranking.rank(store, BLUES, _defects(store))
    assert [(r.profile_id, r.rank) for r in want.rows] == [(ok, 1), (bad, None)]
    assert [(text, note) for text, _, note, _ in re.findall(ROW, blues)] == [
        (_desc(want.rows[0]), f"Q_tech {recommend.load_library(store, W).q[0]:.1f}"),
        ("순위 없음. bad — 핵심", "결함: tail_dropout_ratio"),
    ]
    rows = re.findall(r"<li>(.*?)</li>", blues, re.S)
    assert ["<button>골든 지정</button>" in r for r in rows] == [True, False]
    assert _srcs(blues) == [f"/audio/{pid}?di=di" for pid in (ok, bad)]  # 결함 캡처도 들어 본다
    ((_, full),) = _group_sections(_get(base + ALL_TAB)[2].decode())
    lb = recommend.load_library(store, W)
    assert bad not in lb.ids
    assert _srcs(full) == [f"/audio/{pid}?di=di" for pid in lb.ids]  # 전체 목록에는 없다
    # 폼을 직접 보내도 골든이 되지 않는다
    status, text = _post(base + "/golden", {"archetype": BLUES, "profile_id": bad})
    assert (status, "결함: tail_dropout_ratio" in text) == (409, True)
    assert archetypes.get(store, BLUES).goldens == []


def test_archetype_tab_survives_a_clip_change_and_a_golden_post(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    lb = recommend.load_library(store, W)
    a, b = lb.ids[:2]
    store.write_state(
        "tags", {a: {"label": "x", "tags": [_tag(BLUES, "계열"), _tag(CLEAN, "계열")]}}
    )
    # 클립 고르기 폼이 지금 탭을 함께 보낸다(탭을 고르지 않았으면 보이는 첫 아키타입)
    first = archetypes.load(store)[0].name
    keep = {
        "/archetypes": ("archetype", first),
        BLUES_TAB: ("archetype", BLUES),
        ALL_TAB: ("all", "1"),
    }
    pages = {url: _get(base + url)[2].decode() for url in keep}
    assert {
        url: re.findall(r'<form method="get"><p>(.*?)<label>', html) for url, html in pages.items()
    } == {url: [f'<input type="hidden" name="{k}" value="{v}">'] for url, (k, v) in keep.items()}
    # 지정 폼: 아키타입 탭은 아키타입이 정해져 있고, 전체 탭은 돌아올 탭을 함께 보낸다
    mark = '<input type="hidden" name="all" value="1">'
    assert {url: html.count(mark) for url, html in pages.items()} == {
        "/archetypes": 0,
        BLUES_TAB: 0,
        ALL_TAB: 1 + len(lb.ids),
    }
    form = {"archetype": CLEAN, "profile_id": a, "di": "riff"}
    status, body = _post(base + "/golden", form)
    assert (status, f'href="{CLEAN_TAB}&amp;di=riff"' in body) == (200, True)
    form = {"archetype": BLUES, "profile_id": b, "all": "1"}
    status, body = _post(base + "/golden", form)
    assert (status, f'href="{ALL_TAB}&amp;di=di"' in body) == (200, True)


@pytest.mark.parametrize("tags", [None, {}])
def test_archetypes_page_without_tags_lists_every_capture_and_shows_no_tabs(app, tags):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    if tags is not None:
        store.write_state("tags", tags)
    lb = recommend.load_library(store, W)
    items = archetypes.load(store)
    # 골든을 지정하고 돌아오는 주소(?archetype=)도 같은 화면이다
    for url in ("/archetypes", CLEAN_TAB):
        status, _, body = _get(base + url)
        html = body.decode()
        assert (status, [title for title, _ in _group_sections(html)]) == (200, ["후보"])
        assert (_tabs(html), html.count(".tabs{"), html.count('class="tabs"')) == ([], 1, 0)
        assert _srcs(html) == [f"/audio/{pid}?di=di" for pid in lb.ids]
        # 탭이 없을 때만 아키타입 목록을 보여 준다(링크 없음)
        top = html.split("<ul>")[1].split("</ul>")[0]
        assert _texts(top, "li") == [
            html_lib.escape(f"{x.name} — {x.description} (골든 0)") for x in items
        ]
        assert top.count("<a ") == 0
    status, _, body = _get(base + "/archetypes?archetype=No_Such")
    assert (status, "없는 아키타입: No_Such" in body.decode()) == (404, True)


def test_archetype_tab_without_candidates_is_an_empty_list_with_its_notes(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    archetypes.add(store, "Britpop_Wall", "Oasis")  # 서명이 없는 새 아키타입
    pid = recommend.load_library(store, W).ids[0]
    store.write_state("tags", {pid: {"label": "x", "tags": [_tag(BLUES, "계열")]}})
    ((title, body),) = _group_sections(
        _get(base + "/archetypes?archetype=Britpop_Wall")[2].decode()
    )
    assert (title, _texts(body, "li"), _srcs(body)) == ("Britpop_Wall 후보 (0)", [], [])
    assert _texts(body, "p") == ["Oasis · 골든 0개", ORDER_NOTE, "이 아키타입은 소리 점수가 없다."]
    status, _, body = _get(base + "/archetypes?archetype=No_Such")
    assert (status, "없는 아키타입: No_Such" in body.decode()) == (404, True)


def test_ranking_tab_skips_tags_of_captures_that_left_the_library_and_says_so(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    pid = recommend.load_library(store, W).ids[0]
    tags = {p: {"label": p[:4], "tags": [_tag(BLUES, "계열")]} for p in (pid, "f" * 64)}
    store.write_state("tags", tags)
    status, _, body = _get(base + BLUES_TAB)
    ((title, blues),) = _group_sections(body.decode())
    assert (status, title, _srcs(blues)) == (200, f"{BLUES} 후보 (1)", [f"/audio/{pid}?di=di"])
    assert _texts(blues, "p")[-1] == "라이브러리에서 빠진 태그 1개는 건너뛰었다."


def test_archetypes_page_says_so_when_every_tag_points_outside_the_library(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    gone = {c * 64: {"label": c, "tags": [_tag(BLUES, "계열")]} for c in "ef"}
    store.write_state("tags", gone)
    html = _get(base + "/archetypes")[2].decode()
    # 쓸 태그가 없으니 탭은 없다. 태그가 무시됐다는 것은 알린다
    assert (_tabs(html), [title for title, _ in _group_sections(html)]) == ([], ["후보"])
    notes = [n for n in _texts(html, "p") if "태그" in n]
    assert notes == [f"태그가 붙은 캡처 {len(gone)}개가 모두 라이브러리 밖이라 건너뛰었다."]


@pytest.mark.parametrize(
    ("tags", "message"),
    [
        ({"a" * 64: {"label": "x", "tags": [_tag("No_Such", "계열")]}}, "아키타입이 없다: No_Such"),
        ({"a" * 64: {"label": "x"}}, "tags"),  # 모양이 틀린 파일
        ({"a" * 64: {"label": "x", "tags": [], "rule": "y"}}, "rule"),  # 모르는 키
        ({"a" * 64: {"label": "x", "tags": [_tag(BLUES, "최고")]}}, "tier"),
        (
            {"a" * 64: {"label": "x", "tags": [_tag(BLUES, "핵심"), _tag(BLUES, "약함")]}},
            "같은 아키타입",
        ),
        ([], "tags"),
    ],
)
def test_archetypes_page_rejects_a_bad_tags_file(app, tags, message):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    store.write_state("tags", tags)
    for url in ("/archetypes", ALL_TAB):  # 고른 탭과 상관없이 파일 전체를 검사한다
        status, ctype, body = _get(base + url)
        assert (status, ctype) == (409, "text/plain; charset=utf-8")
        assert message in body.decode()


# ---- 안내(/guide): 전체 흐름과 용어 ----

GUIDE_STEPS = [  # (이름, 누가)
    ("준비", "사람"),
    ("측정", "엔진"),
    ("기준 잡기", "엔진"),
    ("Gate 0 확인", "사람"),
    ("결함 검사", "엔진"),
    ("태그", "에이전트"),
    ("추천", "엔진"),
    ("골든 표시", "사람"),
]
GUIDE_LINKS = {  # 화면이 있는 단계만 이름이 링크다
    "측정": "/",
    "Gate 0 확인": "/gate0",
    "추천": "/archetypes",
    "골든 표시": "/archetypes",
}
GUIDE_TERMS = [
    "프로파일",
    "앰프 전용 캡처",
    "풀 리그 캡처(Amp + Cab)",
    "기준 IR",
    "DI 클립",
    "Gate 0",
    "Q_tech",
    "아키타입",
    "등급",
    "골든",
]


def _guide(base, query=""):
    status, ctype, body = _get(f"{base}/guide{query}")
    assert (status, ctype) == (200, "text/html; charset=utf-8")
    html = body.decode()
    steps = re.findall(r"<li>(.*?)</li>", html.split('<ol class="steps">')[1].split("</ol>")[0])
    return html, steps


def _status(steps):
    """단계 이름 → 그 줄 끝의 현재 수치(수치가 있는 단계만)."""
    found = {}
    for li in steps:
        name = _texts(li, "b")[0]
        for text in re.findall(r'<span class="status">([^<]*)</span>', li):
            found[name] = text
    return found


def test_guide_page_renders_on_an_empty_root(tmp_path):
    # 안내는 아무것도 준비하지 않았을 때 읽는다: 평가·조정·기준 IR이 없어도 떠야 한다
    store = Store(tmp_path / "root")
    server = web.make_server(store, W, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        html, steps = _guide(f"http://127.0.0.1:{server.server_address[1]}")
    finally:
        server.shutdown()
        server.server_close()
    assert [(_texts(li, "b")[0], _texts(li, "small")[0]) for li in steps] == GUIDE_STEPS
    assert _status(steps) == {
        "Gate 0 확인": "아직 없음",
        "결함 검사": "아직 없음",
        "태그": "캡처 0개",
        "골든 표시": "골든 0개",
    }
    assert _texts(html, "dt") == GUIDE_TERMS
    assert _nav(html) == NAV_NAMES
    # 추천은 요구사항에 가까운 순서다. 골든은 그 결과에 붙이는 표시이고 계산에 쓰이지 않는다
    why = {_texts(li, "b")[0]: re.findall(r'<div class="why">(.*?)</div>', li)[0] for li in steps}
    assert ("요구사항" in why["추천"], "계산에는 쓰지 않" in why["골든 표시"]) == (True, True)
    # 결함 검사는 엔진이 측정값으로 한다 — 귀로 들을 필요가 없다는 것을 그 줄이 말한다
    what = {_texts(li, "b")[0]: re.findall(r"<div>(.*?)</div>", li)[0] for li in steps}
    assert ("측정값" in what["결함 검사"], "귀로 들을 필요가 없다" in why["결함 검사"]) == (
        True,
        True,
    )


def test_guide_page_lists_the_flow_with_live_counts_and_writes_nothing(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    review = _review_ids(store)
    lb = recommend.load_library(store, W)
    for name, pid in [
        ("Blues_EoB_Vocal", lb.ids[0]),
        ("Blues_EoB_Vocal", lb.ids[1]),
        ("Clean_Glassy_Funk", lb.ids[2]),
    ]:
        archetypes.set_golden(store, name, pid)
    tagged = {pid: {"label": pid[:4], "tags": []} for pid in lb.ids[5:7]}
    store.write_state("tags", tagged)
    before = store.read_state("listening")
    html, steps = _guide(base, "?di=riff")
    assert [(_texts(li, "b")[0], _texts(li, "small")[0]) for li in steps] == GUIDE_STEPS
    links = {_texts(li, "b")[0]: re.findall(r'<b><a href="([^"]*)">', li) for li in steps}
    assert links == {
        name: [f"{GUIDE_LINKS[name]}?di=riff"] if name in GUIDE_LINKS else []
        for name, _ in GUIDE_STEPS
    }
    assert len(review) >= 1
    assert _status(steps) == {
        "Gate 0 확인": f"확인 필요 {len(review)}개",
        "결함 검사": "결함 0개",
        "태그": f"캡처 {len(tagged)}개",
        "골든 표시": "골든 3개",
    }
    # 한 줄에 한 사실: 긴 문단·표가 없다
    assert (html.count("<table"), _texts(html, "p")) == (0, [])
    # 단계마다 무엇을 하는지 한 줄, 왜 하는지 한 줄. 명령어는 싣지 않는다
    assert [len(re.findall(r'<div( class="why")?>', li)) for li in steps] == [2] * len(steps)
    assert [li.count('<div class="why">') for li in steps] == [1] * len(steps)
    assert (
        re.findall(r"<code>|calibrate|verify|evaluate|set-di|set-reference-ir|nam-map", html) == []
    )
    assert len(_texts(html, "dd")) == len(GUIDE_TERMS)
    # 선에 걸린 캡처가 생기면 그 개수가 나온다(Gate 0 pass만 센다)
    bad = [lb.ids[3], lb.ids[4]]
    for pid in (*bad, review[0]):
        set_qtech_raw(store, pid, ring_peak_db=qtech.FAIL_LINE["ring_peak_db"])
    assert _status(_guide(base)[1])["결함 검사"] == f"결함 {len(bad)}개"
    # 안내를 여는 것만으로는 아무 기록도 남지 않는다
    assert (before, store.read_state("listening")) == (None, None)


def test_guide_page_before_gate0_calibration_shows_no_count_but_reports_broken_state(app):
    store, _, base, _ = app
    # 평가는 했지만 Gate 0 조정 전: 확인 필요 개수는 아직 없다
    gate0_cal = store.calibration_dir / "gate0.json"
    saved = gate0_cal.read_text()
    gate0_cal.unlink()
    status = _status(_guide(base)[1])
    assert (status["Gate 0 확인"], status["결함 검사"]) == ("아직 없음", "아직 없음")
    # 준비는 됐는데 상태 파일이 깨진 것은 '아직 없음'으로 덮지 않는다
    gate0_cal.write_text(saved)
    (store.state_dir / "labels.json").write_text("{not json")
    status, ctype, _ = _get(base + "/guide")
    assert (status, ctype) == (409, "text/plain; charset=utf-8")


def test_pages_work_with_an_old_qtech_spearman_record_and_leave_it_alone(app):
    store, entries, base, tmp_path = app
    sha = _configure_audio(store, tmp_path)
    old = {"kind": "qtech_spearman", "rho": 0.4, "n": 15, "ir_sha256": sha}
    store.write_state("listening", [old])
    # 없어진 단계가 남긴 표본 파일도 그대로 둔다
    sample = store.state_dir / "qtech_sample.json"
    sample.write_text('{"seed": 1, "profile_ids": [], "ir_sha256": "' + sha + '"}')
    lb = recommend.load_library(store, W)
    archetypes.set_golden(store, "Blues_EoB_Vocal", lb.ids[0])
    pages = ("/guide", "/", "/gate0", "/archetypes", "/recommend?archetype=Blues_EoB_Vocal")
    assert [_get(base + page)[0] for page in pages] == [200] * len(pages)
    pid = by_name(entries)["cal-near"].profile_id
    assert _post(base + "/gate0/decide", {"profile_id": pid, "decision": "pass"})[0] == 200
    assert [r["kind"] for r in store.read_state("listening")] == [
        "qtech_spearman",
        "gate0_decision",
    ]
    assert store.read_state("listening")[0] == old
    assert sample.is_file()
