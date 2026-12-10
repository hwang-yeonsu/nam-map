"""로컬 화면: 127.0.0.1 바인드, 순위표·Gate 0 결정·골든 지정·추천."""

import colorsys
import hashlib
import html as html_lib
import http.client
import io
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from html.parser import HTMLParser

import numpy as np
import pyloudnorm as pyln
import pytest
import soundfile as sf
from fixtures import a2_dict, write_nam
from pipeline_fixtures import (
    build_library,
    by_name,
    drop_result_inputs,
    set_features,
    set_qtech_raw,
    write_gate0_thresholds,
    write_retired_leftovers,
)
from scipy.signal import fftconvolve

from nam_map import (
    archetypes,
    dsp,
    features,
    pipeline,
    qtech,
    ranking,
    render,
    runner,
    web,
)
from nam_map.nam_file import read_nam
from nam_map.store import Store


@pytest.fixture
def app(tmp_path):
    store, entries = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    server = web.make_server(store, port=0)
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


class _StayPut(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # 303을 따라가지 않는다 — 돌아갈 주소(Location)를 그대로 본다


_NO_REDIRECT = urllib.request.build_opener(_StayPut)


def _post(url, data, headers=None):
    """(상태, 본문). 저장에 성공하면 (303, 돌아갈 주소)다."""
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, body, headers=headers or {}, method="POST")
    try:
        with _NO_REDIRECT.open(req) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        if e.code == 303:
            return 303, e.headers["Location"]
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
    """재생 단추가 누를 때 받을 소리 주소들(누르기 전에는 요청하지 않는다)."""
    return re.findall(r'<button type="button" class="play" data-src="([^"]*)"', html)


def _options(html):
    """옆 막대 '들을 클립'의 [(값, 고른 것)]."""
    (form,) = re.findall(r'<form class="clip".*?</form>', html, re.S)
    return re.findall(r'<option value="([^"]*)"( selected)?>', form)


def _usable(store):
    """추천·골든 대상 → Q_tech(id 정렬 순)."""
    return pipeline.usable_qtech(store, pipeline.list_profiles(store))


def _ids(store):
    return list(_usable(store))


def test_binds_loopback_only(app):
    store, *_ = app
    server = web.make_server(store, port=0)
    assert server.server_address[0] == "127.0.0.1"
    server.server_close()


# 라이브러리 표 한 줄: 상태 코드, 이름, 파일, 보이는 상태, 사유, 종류, 기술 품질
LIB_ROW = (
    r'<tr data-status="(\w+)" data-name="[^"]*"><td><span class="name">([^<]*)</span>'
    r'<span class="file">([^<]*)</span></td><td><span class="st st-\1">([^<]*)</span></td>'
    r'<td>([^<]*)</td><td>([^<]*)</td><td class="num">([^<]*)</td></tr>'
)
STATUS_SHOWN = {  # 캡처마다 상태 하나: data-status는 코드, 칸은 일반어
    "usable": "추천 대상",
    "needs_review": "확인 필요",
    "cab": "캐비넷 포함",
    "defect": "결함",
    "unmeasured": "측정 전",
    "excluded": "제외",
    "failed": "읽기 실패",
}
KIND_SHOWN = {None: "", "amp": "앰프 전용 캡처", "amp_cab": "풀 리그 캡처(Amp + Cab)"}


def _library(html):
    """라이브러리 표: 파일 → (상태 코드, 이름, 보이는 상태, 사유, 종류, 기술 품질). 화면 순서."""
    rows = re.findall(LIB_ROW, html)
    return {f: (st, name, shown, why, kind, q) for st, name, f, shown, why, kind, q in rows}


def _status_of(store, profiles):
    """캡처마다 있어야 할 상태: 포함 여부 → 측정 → 캐비넷 판정 → 결함."""
    judg = pipeline.gate0_judgments(store, profiles)
    bad = pipeline.qtech_defects(store, profiles)
    out = {}
    for p in profiles:
        if p.admission.status.value != "included":
            out[p.profile_id] = p.admission.status.value
        elif p.profile_id not in judg:
            out[p.profile_id] = "unmeasured"
        elif judg[p.profile_id].verdict != "pass":
            out[p.profile_id] = judg[p.profile_id].verdict
        else:
            out[p.profile_id] = "defect" if bad.get(p.profile_id) else "usable"
    return out


def test_index_lists_every_profile_with_status(app):
    store, _, base, _ = app
    status, ctype, body = _get(base + "/")
    html = body.decode()
    assert (status, ctype) == (200, "text/html; charset=utf-8")
    profiles = pipeline.list_profiles(store)
    want = _status_of(store, profiles)
    n = Counter(want.values())
    assert n == {"usable": 48, "needs_review": 4, "cab": 1, "excluded": 1}  # 픽스처가 고루 있다
    scores = pipeline.qtech_scores(store, profiles)
    names = ranking.display_names(store, profiles)
    rows = _library(html)
    assert html.count("<tr data-status=") == len(rows) == len(profiles)
    # 이름은 '톤 제목 / 캡처 이름'(픽스처에는 이름 파일이 없어 파일 이름), 칸은 모두 일반어
    assert rows == {
        f"{p.path.parent.name}/{p.path.name}": (
            want[p.profile_id],
            names[p.profile_id],
            STATUS_SHOWN[want[p.profile_id]],
            "페달 캡처" if p.admission.reason == "gear_type=pedal" else "",
            KIND_SHOWN[p.label],
            f"{qt.q:.1f}" if (qt := scores.get(p.profile_id, {}).get(pipeline.RANK_MV)) else "",
        )
        for p in profiles
    }
    # 기술 품질 높은 순, 점수가 없는 캡처는 끝
    shown_q = [r[5] for r in rows.values()]
    filled = [float(v) for v in shown_q if v]
    assert (shown_q[: len(filled)], filled) == ([f"{v:.1f}" for v in filled], sorted(filled)[::-1])
    head = html.split('<table class="table">')[1].split("</thead>")[0]
    assert re.findall(r"<th[^>]*>([^<]*)</th>", head) == [
        "캡처",
        "상태",
        "사유",
        "종류",
        "기술 품질",
    ]
    # 표 위의 숫자 네 개
    tiles = re.findall(r'<span class="label">([^<]*)</span><span class="fig">(\d+)</span>', html)
    assert tiles == [
        ("캡처", str(len(profiles))),
        ("추천 대상", str(n["usable"])),
        ("확인 필요", str(n["needs_review"])),
        ("추천에서 뺀 캡처", str(len(profiles) - n["usable"] - n["needs_review"])),
    ]
    # 상태로 거르는 칸: 있는 상태만, 개수와 함께
    (pick,) = re.findall(r'<select id="filter"[^>]*>(.*?)</select>', html)
    assert re.findall(r'<option value="(\w*)">([^<]*)</option>', pick) == [
        ("", f"전체 {len(profiles)}"),
        *[(s, f"{shown} {n[s]}") for s, shown in STATUS_SHOWN.items() if n[s]],
    ]


def test_index_shows_cab_judged_captures_as_cab(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    decided = _review_ids(store)[0]
    form = {"profile_id": decided, "decision": "cab"}
    assert _post(base + "/gate0/decide", form) == (303, "/gate0?di=di")
    profiles = pipeline.list_profiles(store)
    judg = pipeline.gate0_judgments(store, profiles)
    file_of = {p.profile_id: f"{p.path.parent.name}/{p.path.name}" for p in profiles}
    rows = _library(_get(base + "/")[2].decode())
    assert len(rows) == len(profiles)
    shown = sorted(f for f, r in rows.items() if (r[0], r[2]) == ("cab", "캐비넷 포함"))
    assert shown == sorted(file_of[pid] for pid, d in judg.items() if d.verdict == "cab")
    assert file_of[decided] in shown


def test_index_shows_why_a_defect_capture_is_left_out(app):
    store, entries, base, _ = app
    bad = _ids(store)[0]
    line = qtech.FAIL_LINE
    set_qtech_raw(store, bad, asr_db=line["asr_db"], ring_peak_db=line["ring_peak_db"])
    rows = _library(_get(base + "/")[2].decode())
    file_of = {e.profile_id: f"{e.spec.tone}/{e.path.name}" for e in entries}
    want = dict.fromkeys(file_of.values(), "")
    want[file_of[by_name(entries)["pedal"].profile_id]] = "페달 캡처"  # gear_type=pedal
    want[file_of[bad]] = f"결함: {DEFECT_SHOWN['asr_db']}, {DEFECT_SHOWN['ring_peak_db']}"
    assert {f: r[3] for f, r in rows.items()} == want
    assert (rows[file_of[bad]][0], rows[file_of[bad]][2]) == ("defect", "결함")


DEFECT_SHOWN = {  # 결함 검사 지표 → 화면 이름
    "asr_db": "앨리어싱(거친 고음 잡음)",
    "ring_peak_db": "링잉(초고역에서 삐 하는 소리)",
    "tail_dropout_ratio": "꼬리 끊김(소리 끝이 뚝 끊김)",
}


def _qtech_stale_notes(base):
    """기술 품질을 보이는 두 화면(/, /archetypes)의 (상태, '이전 기준' 줄 수)."""
    got = [_get(base + page) for page in ("/", "/archetypes")]
    return [(status, body.decode().count(web.QTECH_STALE)) for status, _, body in got]


def test_qtech_pages_recalibrate_after_a_gate0_decision_moved_the_calibration_set(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    assert _qtech_stale_notes(base) == [(200, 0), (200, 0)]
    before = store.read_calibration("qtech_meta")["calibration_profiles"]
    pid = by_name(entries)["cal-near"].profile_id  # 조정용 절반의 확인 필요 캡처
    assert _post(base + "/gate0/decide", {"profile_id": pid, "decision": "pass"})[0] == 303
    # 화면을 여는 것이 지금 구성으로 다시 조정한다 — 낡았다는 줄 대신 새 조정이 남는다
    assert _qtech_stale_notes(base) == [(200, 0), (200, 0)]
    assert store.read_calibration("qtech_meta")["calibration_profiles"] == before + 1


def test_qtech_pages_stay_up_while_a_calibration_capture_is_not_measured(app):
    store, entries, base, _ = app
    e = next(e for e in entries if e.spec.gear_type == "amp" and e.side == 0)
    (store.results_dir / f"{e.profile_id}.json").unlink()  # 라이브러리에 넣고 아직 안 잰 상태
    assert _qtech_stale_notes(base) == [(200, 1), (200, 1)]


# ---- 프로파일 탭의 리지라인(2026-12-02 사용자 확정 설계) ----

RIDGE_X0, RIDGE_X1, RIDGE_TOP, RIDGE_RH, RIDGE_PEAK = 190, 690, 26, 32, 38
RIDGE_ROW = (
    r'<g class="ridge( ridge-all)?"><text[^>]*>([^<]*)(?:<title>[^<]*</title>)?</text>(.*?)</g>'
)


def _arch(name):
    """아키타입의 보이는 이름: 저장 이름(주소에 쓰는 값)의 밑줄을 띄어 쓴다."""
    return name.replace("_", " ")


def _ridge_x(everyone, v):
    lo, hi = min(everyone), max(everyone)
    return round(RIDGE_X0 + (RIDGE_X1 - RIDGE_X0) * (v - lo) / (hi - lo), 1)


def test_index_draws_a_ridgeline_per_archetype_above_the_profile_table(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    ids = _ids(store)
    blues, clean, weak = ids[:15], ids[15:29], ids[29]  # 15개는 곡선, 14개는 눈금만
    tags = {p: [_tag(BLUES, "계열")] for p in blues} | {p: [_tag(CLEAN, "핵심")] for p in clean}
    tags[weak] = [_tag(CLEAN, "약함")]  # 기본 등급(핵심+계열)에서는 빠진다
    store.write_state("tags", {p: {"label": p[:4], "tags": t} for p, t in tags.items()})
    html = _get(base + "/")[2].decode()
    r = ranking.ridges(store, _defects(store), "drive_slope", ("핵심", "계열"))
    names = [a.name for a in archetypes.load(store)]
    want = [("전체 · 앰프 전용", r.everyone)] + [(_arch(n), r.rows[n]) for n in names]
    want.append(("어느 아키타입에도 없음", r.untagged))
    rows = re.findall(RIDGE_ROW, html, re.S)
    assert [(top, label) for top, label, _ in rows] == [
        (" ridge-all" if i == 0 else "", f"{n} {len(v)}") for i, (n, v) in enumerate(want)
    ]
    assert (len(r.rows[BLUES]), len(r.rows[CLEAN])) == (len(blues), len(clean))
    for (_, _, g), (_, values) in zip(rows, want, strict=True):
        # 눈금 하나가 캡처 하나, 가로는 그 값. 15개 이상인 줄만 곡선
        ticks = re.findall(r'<rect class="tick" x="([\d.]+)"', g)
        assert sorted(float(x) for x in ticks) == pytest.approx(
            sorted(_ridge_x(r.everyone, v) - 0.4 for v in values)
        )
        assert g.count('class="ridge-area"') == int(len(values) >= 15)
    # 곡선: 전체 분포의 Silverman 띠 폭으로 그 줄의 밀도를 그리고, 줄마다 꼭대기를 맞춘다
    every = np.asarray(r.everyone)
    lo, hi = every.min(), every.max()
    q75, q25 = np.percentile(every, [75, 25])
    bw = 0.9 * min(every.std(), (q75 - q25) / 1.34) * len(every) ** -0.2
    i = 1 + names.index(BLUES)
    floor = RIDGE_TOP + (i + 1) * RIDGE_RH
    (points,) = re.findall(r'class="ridge-area" points="([^"]*)"', rows[i][2])
    xy = [tuple(map(float, p.split(","))) for p in points.split()][1:-1]  # 양 끝은 바닥
    at = [lo + (x - RIDGE_X0) / (RIDGE_X1 - RIDGE_X0) * (hi - lo) for x, _ in xy]
    dens = [np.exp(-0.5 * ((u - np.asarray(r.rows[BLUES])) / bw) ** 2).sum() for u in at]
    assert [y for _, y in xy] == pytest.approx(
        [floor - RIDGE_PEAK * d / max(dens) for d in dens], abs=0.3
    )
    assert min(y for _, y in xy) == pytest.approx(floor - RIDGE_PEAK, abs=0.1)
    assert html.index('class="ridges"') < html.index("<tr data-status=")  # 그림이 표 위
    # 고르는 칸: 측정값 16개(기본 drive_slope), 등급(기본 같은 계열까지). DI 클립은 지킨다
    (form,) = re.findall(r'<form class="controls".*?</form>', html, re.S)
    picks = re.findall(r'<label>([^<]*) <select name="(\w+)" data-auto>(.*?)</select>', form, re.S)
    assert [
        (label, name, re.findall(r'<option value="([^"]*)"[^>]*>([^<]*)</option>', o))
        for label, name, o in picks
    ] == [
        ("Metric", "d", [(d, web.DESCRIPTOR_INFO[d][0]) for d in ranking.DESCRIPTORS]),
        ("등급", "t", [("1", "기준 앰프만"), ("2", "같은 계열까지"), ("3", "일부만 맞음까지")]),
    ]
    assert re.findall(r'<option value="([^"]*)" selected>', form) == ["drive_slope", "2"]
    # 고른 Metric의 설명(어떻게 들어 보면 되는지)이 제목 아래에 한 줄로 나온다
    tip = web.DESCRIPTOR_INFO["drive_slope"][1]
    card = html.split("<h2>아키타입별 분포</h2>")[1].split("</section>")[0]
    assert _texts(card.split("<form")[0], "p") == [html_lib.escape(tip)]
    assert re.findall(r'name="di" value="([^"]*)"', html) == ["di"]  # 고른 클립을 지킨다


def test_index_ridgeline_follows_the_chosen_descriptor_and_tiers(app):
    store, _, base, _ = app
    ids = _ids(store)
    store.write_state(
        "tags",
        {
            ids[0]: {"label": "a", "tags": [_tag(BLUES, "핵심")]},
            ids[1]: {"label": "b", "tags": [_tag(BLUES, "계열")]},
        },
    )
    i = 1 + [a.name for a in archetypes.load(store)].index(BLUES)
    for t, n in (("1", 1), ("2", 2)):  # 핵심만 / 핵심+계열
        rows = re.findall(RIDGE_ROW, _get(base + f"/?d=upmid&t={t}")[2].decode(), re.S)
        assert rows[i][1] == f"{_arch(BLUES)} {n}"
    html = _get(base + "/?d=upmid&t=1")[2].decode()
    r = ranking.ridges(store, _defects(store), "upmid", ("핵심",))
    rows = re.findall(RIDGE_ROW, html, re.S)
    labels = [label for _, label, _ in rows]
    assert labels[-1] == f"어느 아키타입에도 없음 {len(r.untagged)}"
    # 눈금 위치도 고른 Metric(upmid)의 값이다
    for g, values in ((rows[0][2], r.everyone), (rows[i][2], r.rows[BLUES])):
        ticks = re.findall(r'<rect class="tick" x="([\d.]+)"', g)
        assert sorted(float(x) for x in ticks) == pytest.approx(
            sorted(_ridge_x(r.everyone, v) - 0.4 for v in values)
        )
    (form,) = re.findall(r'<form class="controls".*?</form>', html, re.S)
    assert re.findall(r'<option value="([^"]*)" selected>', form) == ["upmid", "1"]
    assert re.findall(r'<text class="axis-title"[^>]*>([^<]*)</text>', html) == [
        web.DESCRIPTOR_INFO["upmid"][0]
    ]


@pytest.mark.parametrize(("query", "message"), [("d=no_such", "없는 Metric"), ("t=4", "t는")])
def test_index_rejects_an_unknown_descriptor_or_tier_choice(app, query, message):
    _, _, base, _ = app
    status, _, body = _get(base + "/?" + query)
    assert (status, message in body.decode()) == (400, True)


def test_index_and_gate0_keep_their_lists_when_the_tags_file_is_bad(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    store.write_state("tags", [])  # 객체가 아니다
    with pytest.raises(ValueError, match="객체") as e:
        ranking.load_tags(store)
    # 캡처 이름은 태그 없이('톤 제목 / 캡처 이름') 보이고, 그 사유를 한 줄로 알린다
    names = html_lib.escape(f"태그를 읽지 못해 캡처 이름을 태그 없이 보여 줍니다: {e.value}")
    status, _, body = _get(base + "/")
    html = body.decode()
    assert (status, html.count('class="ridges"')) == (200, 0)
    assert re.findall(r'<p class="notice bad">([^<]*)</p>', html) == [
        names,
        html_lib.escape(f"분포를 그릴 수 없습니다: {e.value}"),
    ]
    assert html.count("<tr data-status=") == len(entries)  # 표는 그대로
    status, _, body = _get(base + "/gate0")
    html = body.decode()
    assert (status, re.findall(r'<p class="notice bad">([^<]*)</p>', html)) == (200, [names])
    assert [pid for pid, *_ in _rows(html)] == _review_ids(store)


def test_index_shortens_a_long_archetype_name_and_keeps_it_in_a_tooltip(app):
    store, _, base, _ = app
    name = "Very_Long_Archetype_Name_" * 2
    archetypes.add(store, name, "d")
    html = _get(base + "/")[2].decode()
    shown = _arch(name)
    assert re.findall(r"<text[^>]*>([^<]*)<title>([^<]*)</title></text>", html) == [
        (f"{shown[:23]}… 0", shown)
    ]


@pytest.mark.parametrize(
    ("everyone", "row", "curves"),
    [
        ([0.1] * 30, [0.1] * 30, 0),  # 값이 모두 같다(표준편차는 0이 아닌 반올림 오차)
        # 띠 폭이 칸 간격보다 훨씬 좁다: 촘촘한 무리는 밀도가 0으로 떨어진다
        (
            [0.0, 1000.0] + [3.0 + 1e-7 * k for k in range(-50, 50)],
            [3.0 + 1e-7 * k for k in range(-50, 50)],
            1,
        ),
    ],
)
def test_ridgeline_leaves_out_curves_it_cannot_draw(everyone, row, curves):
    svg = web._ridgeline(ranking.Ridges(everyone=everyone, rows={"A": row}, untagged=[]), "x")
    points = re.findall(r'class="ridge-area" points="([^"]*)"', svg)
    assert len(points) == curves
    assert all(np.isfinite(float(c)) for p in points for xy in p.split() for c in xy.split(","))


def test_ridgeline_grid_is_finer_than_the_bandwidth():
    rng = np.random.default_rng(0)
    everyone = [*rng.normal(0, 1, 300), 80.0]  # 먼 값 하나 때문에 띠 폭이 121칸 간격보다 좁다
    svg = web._ridgeline(ranking.Ridges(everyone=everyone, rows={}, untagged=[]), "x")
    every = np.asarray(everyone)
    q75, q25 = np.percentile(every, [75, 25])
    bw = 0.9 * min(every.std(), (q75 - q25) / 1.34) * len(every) ** -0.2
    span = every.max() - every.min()
    assert span / 120 > bw  # 고정 121칸이면 칸 간격이 띠 폭보다 넓다
    (points,) = re.findall(r'class="ridge-area" points="([^"]*)"', svg)
    assert len(points.split()) == min(2000, max(121, int(np.ceil(4 * span / bw)))) + 2


def test_ridgeline_survives_a_subnormal_bandwidth():
    everyone = [0.0] * 50 + [1e-305] * 50 + [1000.0]
    svg = web._ridgeline(ranking.Ridges(everyone=everyone, rows={}, untagged=[]), "x")
    assert re.findall(r'<g class="(ridge[^"]*)">', svg) == ["ridge ridge-all", "ridge"]


def test_ridgeline_axis_numbers_stay_inside_the_picture():
    hi = 100.0  # 가장 넓은 숫자가 오른쪽 끝에 온다
    svg = web._ridgeline(ranking.Ridges(everyone=[-4.2, hi], rows={}, untagged=[]), "x")
    (width,) = map(float, re.findall(r'viewBox="0 0 ([\d.]+) ', svg))
    (size,) = map(float, re.findall(r"\.ridges text\{[^}]*font-size:([\d.]+)px", web._STYLE))
    marks = re.findall(r'<text x="([\d.]+)" y="[\d.]+" text-anchor="(\w+)">(-?[\d.]+)</text>', svg)
    assert [t for *_, t in marks] == [f"{m:.1f}" for m in np.linspace(-4.2, hi, 5)]
    # 숫자 폭은 한 글자 0.6em으로 어림한다. 숫자마다 양 끝이 그림 안에 든다
    share = {"start": 0.0, "middle": 0.5, "end": 1.0}
    for x, anchor, text in marks:
        w = 0.6 * size * len(text)
        left = float(x) - share[anchor] * w
        assert (left >= 0, left + w <= width) == (True, True), (x, anchor, text)


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("A" * 24, "A" * 24),  # 라틴 24자는 그대로
        ("A" * 25, "A" * 23 + "…"),
        ("가" * 12, "가" * 12),  # 넓은 글자는 2칸: 12자 = 24칸
        ("가" * 13, "가" * 11 + "…"),
    ],
)
def test_ridgeline_shortens_labels_by_their_width(name, shown):
    svg = web._ridgeline(ranking.Ridges(everyone=[0.0, 1.0], rows={name: [0.0]}, untagged=[]), "x")
    labels = re.findall(r"<text[^>]*>([^<]*?) \d+(?:<title>([^<]*)</title>)?</text>", svg)
    assert labels[1] == (shown, "" if shown == name else name)


def test_index_says_so_when_no_capture_can_be_drawn(app):
    store, entries, base, _ = app
    for pid in _defects(store):
        set_qtech_raw(store, pid, tail_dropout_ratio=qtech.FAIL_LINE["tail_dropout_ratio"])
    status, _, body = _get(base + "/")
    html = body.decode()
    assert (status, html.count('class="ridges"')) == (200, 0)
    assert re.findall(r'<p class="empty">([^<]*)</p>', html) == [
        "그릴 캡처가 없습니다(결함 없는 앰프 전용 캡처 0개)."
    ]
    assert html.count("<tr data-status=") == len(entries)  # 표는 그대로


def test_audio_requires_reference_ir(app):
    _, entries, base, _ = app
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
    assert status == 200
    assert body.decode().count('name="profile_id"') == sum(
        d.verdict == "needs_review"
        for d in pipeline.gate0_judgments(store, pipeline.list_profiles(store)).values()
    )
    # 저장하면 그 화면으로 돌아간다(303) — 새로고침해도 다시 저장하지 않는다
    form = {"profile_id": pid, "decision": "pass"}
    assert _post(base + "/gate0/decide", form) == (303, "/gate0?di=di")
    assert pipeline.gate0_decisions(store) == {pid: "pass"}
    (rec,) = [r for r in store.read_state("listening") if r["kind"] == "gate0_decision"]
    assert rec["ir_sha256"] == sha
    status, body = _post(base + "/gate0/decide", {"profile_id": pid, "decision": "nope"})
    assert (status, body) == (400, "결정은 pass|cab: 'nope'")


def test_unknown_path_is_404(app):
    _, _, base, _ = app
    status, ctype, body = _get(base + "/nope")
    html = body.decode()
    assert (status, ctype, _texts(html, "h1")) == (404, web.HTML_TYPE, ["찾을 수 없습니다"])
    assert re.findall(r'<p class="err">([^<]*)</p>', html) == ["없는 주소: /nope"]
    assert _post(base + "/nope", {}) == (404, "not found")


@pytest.mark.parametrize(
    ("query", "status", "reason"),
    [
        (
            "/archetypes?archetype=%3Cscript%3Ex%3C%2Fscript%3E",
            404,
            "없는 아키타입: <script>x</script>",
        ),
        ("/?d=%3Cb%3E", 400, "없는 Metric: '<b>'"),
        ("/gate0?di=%22%3E%3Ci%3E", 404, "없는 DI 클립: '\"><i>'"),
    ],
)
def test_screen_errors_show_the_request_value_as_text(app, query, status, reason):
    _, _, base, _ = app
    # 사유에는 요청 값이 들어 있다 — 글자로만 보이고 화면의 일부가 되지 않는다
    assert _error(base + query) == (status, reason)
    html = _get(base + query)[2].decode()
    assert (html.count("<script>"), _texts(html, "h1")) == (1, [ERROR_TITLES[status]])
    assert re.findall(r'<p class="links">(.*?)</p>', html) == [
        '<a href="/archetypes">추천으로</a><a href="/guide">안내 보기</a>'
    ]


ERROR_TITLES = {400: "요청을 처리할 수 없습니다", 404: "찾을 수 없습니다"}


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
    assert status == 303
    assert pipeline.gate0_decisions(store) == {pid: "pass"}


@pytest.mark.parametrize("length", ["abc", "²"])  # '²'는 isdigit()이 참이지만 int()가 못 읽는다
def test_malformed_content_length_is_400(app, length):
    conn = http.client.HTTPConnection("127.0.0.1", int(app[2].rsplit(":", 1)[1]))
    conn.putrequest("POST", "/golden")
    conn.putheader("Content-Length", length)
    conn.endheaders()
    resp = conn.getresponse()
    assert (resp.status, "Content-Length" in resp.read().decode()) == (400, True)
    conn.close()


def test_a_post_body_over_the_cap_is_413_before_it_is_read(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    pid = by_name(entries)["cal-near"].profile_id
    form = {"profile_id": pid, "decision": "pass"}
    fill = web.MAX_FORM_BYTES - len(urllib.parse.urlencode({**form, "pad": ""}))
    status, _ = _post(base + "/gate0/decide", {**form, "pad": "x" * fill})  # 상한까지는 받는다
    assert (status, pipeline.gate0_decisions(store)) == (303, {pid: "pass"})
    # 본문은 보내지 않는다 — 서버가 읽으려 들면 시간 초과로 실패한다
    conn = http.client.HTTPConnection("127.0.0.1", int(base.rsplit(":", 1)[1]), timeout=5)
    conn.putrequest("POST", "/gate0/decide")
    conn.putheader("Content-Length", str(web.MAX_FORM_BYTES + 1))
    conn.endheaders()
    resp = conn.getresponse()
    assert (resp.status, str(web.MAX_FORM_BYTES) in resp.read().decode()) == (413, True)
    conn.close()


def test_every_response_carries_the_security_headers(app):
    _, entries, base, _ = app
    port = base.rsplit(":", 1)[1]
    requests = [
        urllib.request.Request(base + "/"),
        urllib.request.Request(base + "/nope"),
        urllib.request.Request(base + "/", headers={"Host": f"evil.example:{port}"}),
        urllib.request.Request(f"{base}/audio/{by_name(entries)['cal-near'].profile_id}"),
        urllib.request.Request(base + "/", method="PUT"),  # 표준 라이브러리가 직접 답한다
    ]
    got = []
    for req in requests:
        try:
            with urllib.request.urlopen(req) as r:
                status, headers = r.status, r.headers
        except urllib.error.HTTPError as e:
            status, headers = e.code, e.headers
        got.append((status, headers["X-Content-Type-Options"], headers["X-Frame-Options"]))
    # 200 페이지, 404, 403(남의 Host), 409(기준 IR 없음), 501(없는 메서드)
    assert got == [(s, "nosniff", "DENY") for s in (200, 404, 403, 409, 501)]


def test_an_unexpected_error_is_500_with_the_traceback_only_in_the_server_log(
    app, monkeypatch, capsys
):
    _, _, base, tmp_path = app
    secret = str(tmp_path / "internal" / "path")

    def broken(*args, **kwargs):
        raise RuntimeError(secret)

    monkeypatch.setattr(pipeline, "list_profiles", broken)
    status, ctype, body = _get(base + "/")
    html = body.decode()
    assert (status, ctype, _texts(html, "h1")) == (500, web.HTML_TYPE, ["서버 오류가 났습니다"])
    assert (re.findall(r'<p class="err">([^<]*)</p>', html), secret in html) == (
        ["internal server error"],
        False,
    )
    err = capsys.readouterr().err
    assert ("Traceback" in err, f"RuntimeError: {secret}" in err) == (True, True)


class _HungUpSocket:
    """클라이언트가 끊은 연결: 보낸 요청은 읽히고, 응답을 쓰면 실제 소켓처럼 `error`가 난다."""

    def __init__(self, request: bytes, error: OSError) -> None:
        self.request, self.error, self.writes = request, error, 0

    def makefile(self, mode: str, *args) -> io.BytesIO:
        return io.BytesIO(self.request)

    def sendall(self, data) -> None:
        self.writes += 1
        raise self.error


@pytest.mark.parametrize("error", [BrokenPipeError, ConnectionResetError])
def test_a_client_that_hung_up_gets_no_second_response(tmp_path, error):
    server = web.make_server(Store(root=tmp_path), port=0)
    host = f"127.0.0.1:{server.server_address[1]}"
    sock = _HungUpSocket(f"GET /guide HTTP/1.0\r\nHost: {host}\r\n\r\n".encode(), error())
    try:
        server.RequestHandlerClass(sock, ("127.0.0.1", 0), server)  # 예외 없이 끝난다
    finally:
        server.server_close()
    assert sock.writes == 1


def test_archetype_names_are_escaped_in_the_list_and_url_encoded_in_tab_links(app):
    store, _, base, _ = app
    archetypes.add(store, "A B&C", "x<y")
    html = _get(base + "/archetypes")[2].decode()
    # 태그가 없으면 탭 없이 목록만 있다
    item = '<li><b>A B&amp;C</b><span>x&lt;y</span><span class="note">골든 0</span></li>'
    assert html.count(item) == 1
    pid = _ids(store)[0]
    store.write_state("tags", {pid: {"label": "one", "tags": [_tag("A B&C", "계열")]}})
    html = _get(base + ALL_TAB)[2].decode()
    tab = '<a class="tab" href="/archetypes?archetype=A%20B%26C">A B&amp;C<span class="n">1</span>'
    assert (html.count(tab), html.count('<option value="A B&amp;C">A B&amp;C</option>')) == (
        1,
        len(_ids(store)),  # 전체 탭의 골든 지정 칸마다
    )
    html = _get(base + "/archetypes?archetype=A%20B%26C")[2].decode()
    here = '<span class="tab" aria-current="page">A B&amp;C<span class="n">1</span></span>'
    assert (html.count("<h2>A B&amp;C</h2>"), html.count(here)) == (1, 1)
    # 클립 고르기(지금 탭을 지킨다)와 골든 별 폼
    assert html.count('<input type="hidden" name="archetype" value="A B&amp;C">') == 2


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
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)  # 기본 클립 이름 = "di"
    _write_clip(store, "riff")
    profiles = pipeline.list_profiles(store)
    judg = pipeline.gate0_judgments(store, profiles)
    pids = (
        [p.profile_id for p in profiles if p.profile_id in judg]
        if page == "/gate0"
        else _ids(store)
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
    assert [href for href, _ in _nav(_get(f"{base}/gate0?di=riff")[2].decode())] == [
        f"{url}{'&amp;' if '?' in url else '?'}di=riff" for url, _ in web.NAV
    ]
    # 저장하면 고른 클립 그대로 그 화면에 돌아간다. 골든은 그 캡처의 줄로 돌아간다
    pid = by_name(entries)["cal-near"].profile_id
    form = {"profile_id": pid, "decision": "pass", "di": "riff"}
    assert _post(base + "/gate0/decide", form) == (303, "/gate0?di=riff")
    gold = _ids(store)[0]
    form = {"archetype": "Clean_Glassy_Funk", "profile_id": gold, "di": "riff"}
    back = f"/archetypes?archetype=Clean_Glassy_Funk&di=riff#c-{gold}"
    assert _post(base + "/golden", form) == (303, back)


def test_clip_names_are_escaped_in_html_and_urls(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    name = 'a&b"c'
    _write_clip(store, name)
    html = _get(f"{base}/archetypes?di={urllib.parse.quote(name, safe='')}")[2].decode()
    assert ("a&amp;b&quot;c", " selected") in _options(html)
    ids = _ids(store)
    assert _srcs(html)[0] == f"/audio/{ids[0]}?di=a%26b%22c"
    assert html.count('<input type="hidden" name="di" value="a&amp;b&quot;c">') == len(ids)


@pytest.mark.parametrize("path", ["/gate0/decide", "/golden"])
def test_post_with_an_unknown_clip_saves_nothing(app, path):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    pid = by_name(entries)["cal-near"].profile_id
    forms = {
        "/gate0/decide": {"profile_id": pid, "decision": "pass", "di": "nope"},
        "/golden": {"archetype": "Clean_Glassy_Funk", "profile_id": _ids(store)[0], "di": "nope"},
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
    ("/archetypes", "추천"),
    ("/", "라이브러리"),
    ("/gate0", "캐비넷 확인"),
    ("/guide", "안내"),
]


def _nav(html):
    """옆 막대의 화면 목록: [(주소, 이름)]."""
    (nav,) = re.findall(r'<nav id="nav" class="nav" aria-label="화면">(.*?)</nav>', html, re.S)
    links = re.findall(r'<a href="([^"]*)"[^>]*>(.*?)</a>', nav, re.S)
    return [(href, re.findall(r"<span>([^<]*)</span>", inner)[0]) for href, inner in links]


def _nav_marks(html):
    """(지금 화면 표시가 붙은 주소들, 캐비넷 확인에 붙은 수들)."""
    (nav,) = re.findall(r'<nav id="nav"[^>]*>(.*?)</nav>', html, re.S)
    here = re.findall(r'<a href="([^"]*)" aria-current="page">', nav)
    return here, re.findall(r'<span class="count" title="확인 필요">(\d+)</span>', nav)


def test_nav_shows_names_and_keeps_the_urls_and_the_clip(app):
    store, _, base, tmp_path = app
    assert _nav(_get(base + "/")[2].decode()) == NAV_NAMES  # 기본 클립 미설정 — di 없음
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    want = [(f"{u}{'&amp;' if '?' in u else '?'}di=riff", name) for u, name in NAV_NAMES]
    assert _nav(_get(f"{base}/gate0?di=riff")[2].decode()) == want


def test_nav_marks_the_screen_and_counts_the_captures_left_to_check(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    review = _review_ids(store)
    assert len(review) >= 2
    pages = {url: _nav_marks(_get(base + url)[2].decode()) for url, _ in NAV_NAMES}
    assert pages == {url: ([f"{url}?di=di"], [str(len(review))]) for url, _ in NAV_NAMES}
    assert _post(base + "/gate0/decide", {"profile_id": review[0], "decision": "cab"})[0] == 303
    assert _nav_marks(_get(base + "/")[2].decode()) == (["/?di=di"], [str(len(review) - 1)])
    for pid in review[1:]:
        assert _post(base + "/gate0/decide", {"profile_id": pid, "decision": "pass"})[0] == 303
    assert _nav_marks(_get(base + "/gate0")[2].decode()) == (["/gate0?di=di"], [])  # 다 정했다


def test_page_is_one_offline_file(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    for url in ("/archetypes", "/", "/gate0", "/guide", "/nope"):
        html = _get(base + url)[2].decode()
        # 스타일·스크립트가 하나씩 안에 있고, 밖에서 받는 자원(글꼴·스크립트·그림)이 없다
        assert (html.count("<style>"), html.count("<script>")) == (1, 1), url
        assert re.findall(r"<link|<script [^>]*src|<img|@import|url\(|https?://", html) == [], url
    html = _get(base + "/gate0")[2].decode()
    (css,) = re.findall(r"<style>(.*?)</style>", html, re.S)
    assert css.count("@media (prefers-color-scheme:dark)") == 1
    # 두 결정 단추는 모양이 다르고(채움·점선), 글자는 그대로다
    looks = dict(re.findall(r"button\[value=(pass|cab)\]\{([^}]*)\}", css))
    assert (sorted(looks), looks["pass"] != looks["cab"]) == (["cab", "pass"], True)
    assert re.findall(r'<button name="decision" value="(\w+)">([^<]*)</button>', html) == [
        ("pass", "앰프 전용"),
        ("cab", "캐비넷 포함"),
    ] * len(_review_ids(store))


def test_long_tab_rows_and_messages_stay_on_screen():
    wide, narrow = web._STYLE.split("@media (max-width:900px){")
    # 아키타입 탭: 넓은 화면은 줄을 바꾸고, 좁은 화면은 한 줄로 두고 옆으로 민다
    assert re.findall(r"\.tabs\{([^}]*)\}", wide) == [
        "display:flex;flex-wrap:wrap;gap:4px;margin-bottom:24px"
    ]
    assert re.findall(r"\.tabs\{([^}]*)\}", narrow) == ["flex-wrap:nowrap;overflow-x:auto"]
    # 공백 없는 긴 사유도 알림 상자 안에서 줄을 바꾼다
    (toast,) = re.findall(r"\.toast\{([^}]*)\}", wide)
    assert "overflow-wrap:anywhere" in toast.split(";")
    # 좁은 화면의 단추 줄은 순위 번호가 있는 줄에서만 이름 칸에 맞춰 들인다
    assert re.findall(r"((?:\.rk~)?\.acts)\{margin-left:(\w+)\}", narrow) == [
        (".acts", "0"),
        (".rk~.acts", "40px"),
    ]


def _root_colors(block: str) -> dict[str, str]:
    """`:root{...}` 한 덩어리의 색 토큰(이름 → #rrggbb, 세 자리는 늘린다)."""
    found = re.findall(r"--([\w-]+):#([0-9a-f]{6}|[0-9a-f]{3})\b", block)
    return {k: "#" + (v if len(v) == 6 else "".join(ch * 2 for ch in v)) for k, v in found}


def _rgb(color: str) -> tuple[float, float, float]:
    r, g, b = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return r, g, b


def _contrast(a: str, b: str) -> float:
    """WCAG 대비."""

    def lum(color: str) -> float:
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in _rgb(color))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_accent_family_is_one_blue_that_stays_readable_in_both_themes():
    light = web._STYLE.split(":root{", 1)[1].split("}", 1)[0]
    dark = web._STYLE.split("@media (prefers-color-scheme:dark){:root{", 1)[1].split("}", 1)[0]
    for block in (light, dark):
        c = _root_colors(block)
        # 2026-12-09 사용자 지시 '갈색 말고 밝은 계열': 강조색·재생 표시등·등급 색이 모두 파랑 하나
        roles = ("accent", "lamp", "t1", "t2", "t3")
        hues = [colorsys.rgb_to_hls(*_rgb(c[k]))[0] * 360 for k in roles]
        assert [200 <= h <= 225 for h in hues] == [True] * len(roles), hues
        # 글자로 쓰는 강조색은 어느 바탕에서도 4.5:1, 강조색 단추 위 글자도 4.5:1
        assert min(_contrast(c["accent"], c[s]) for s in ("bg", "side", "card", "raised")) >= 4.5
        assert _contrast(c["on-accent"], c["accent"]) >= 4.5
        # 표시등은 카드 위에서 3:1(글자 아닌 표시)
        assert _contrast(c["lamp"], c["card"]) >= 3
        # 등급 색: 기준 앰프 > 같은 계열 > 일부만 맞음 순서로 진하고, 가장 옅은 것도 카드 위 2:1
        tiers = [_contrast(c[t], c["card"]) for t in ("t1", "t2", "t3")]
        assert tiers == sorted(set(tiers), reverse=True), tiers
        assert tiers[-1] >= 2, tiers
        # 순위 표의 맞춤 칸은 등급 1 색을 최대 55%까지 깐다(p * 0.55%) — 그 위 숫자도 4.5:1
        cell = "#" + "".join(
            f"{round(0.55 * a * 255 + 0.45 * b * 255):02x}"
            for a, b in zip(_rgb(c["t1"]), _rgb(c["card"]), strict=True)
        )
        assert _contrast(c["fg"], cell) >= 4.5


def test_players_ask_for_no_sound_until_one_is_pressed(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_refs(store)
    for url in ("/gate0", "/archetypes"):
        html = _get(base + url)[2].decode()
        # 소리는 화면 아래 재생 막대 하나에서 난다. 막대는 주소 없이 시작하고, 단추가 주소를 든다
        assert re.findall(r"<audio[^>]*>", html) == ['<audio id="audio" controls preload="none">']
        assert len(_srcs(html)) == html.count('class="play"') >= 1
    assert store.read_state("listening") is None
    assert list((store.root / render.RENDER_DIR).glob("*")) == []


def test_list_items_are_rows_on_every_listening_page(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    pages = {page: _get(base + page)[2].decode() for page in ("/gate0", "/archetypes")}
    # 어느 청취 화면이든 '소리는 기준 IR을 거친다'는 안내가 한 번, 첫 재생 단추보다 앞에 나온다
    note = f'<p class="hint">{IR_NOTE}</p>'
    assert {page: html.count(note) for page, html in pages.items()} == dict.fromkeys(pages, 1)
    assert [html.index(note) < html.index('class="play"') for html in pages.values()] == [True] * 2
    lists = {page: re.findall(r"<(ul|ol)([^>]*)>", html) for page, html in pages.items()}
    assert lists == {
        "/gate0": [("ol", ' class="rows"')],
        "/archetypes": [("ul", ' class="arch-list"'), ("ol", ' class="rows"')],  # 아키타입, 후보
    }


# --- 캡처 이름: '톤 제목 / 캡처 이름'(장비 이름은 캡처와 맞지 않는 일이 많아 쓰지 않는다) ---


def _texts(html, tag):
    """`<tag>` 안에서 태그를 걷어 낸, 화면에 보이는 글자. `<p>`는 `<path>`와 다르다."""
    inner = re.findall(rf"<{tag}(?:\s[^>]*)?>(.*?)</{tag}>", html, re.S)
    return [" ".join(re.sub(r"<[^>]+>", " ", x).split()) for x in inner]


ROW = (
    r'<li class="row" id="c-([0-9a-f]+)">(?:<span class="rk">([^<]*)</span>)?<div class="who">'
    r'<span class="name">([^<]*)</span><span class="meta">(.*?)</span></div>'
    r'<div class="acts">(.*?)</div></li>'
)


def _rows(html):
    """후보·확인 목록의 줄: [(id, 순위, 이름, [설명 칸 글자], 단추 HTML)]."""
    return [
        (pid, rank, name, re.findall(r"<span[^>]*>([^<]*)</span>", meta), acts)
        for pid, rank, name, meta, acts in re.findall(ROW, html, re.S)
    ]


def test_pages_name_every_capture_by_tone_title_and_capture_name(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    profiles = pipeline.list_profiles(store)
    by_id = {p.profile_id: p for p in profiles}
    review, usable = _review_ids(store), _ids(store)
    # 확인 필요 하나, 추천 대상 하나의 톤 폴더에 TONE3000 이름 파일을 둔다
    picks = [by_id[review[0]], by_id[usable[0]]]
    for folder in {p.path.parent for p in picks}:
        (folder / "tone.json").write_text(json.dumps({"title": f"Pack  {folder.name}", "id": 7}))
        names = {p.path.stem: f"Capture {p.path.stem}" for p in picks if p.path.parent == folder}
        (folder / "models.json").write_text(json.dumps(names))
    names = ranking.display_names(store, profiles)
    assert [names[p.profile_id] for p in picks] == [
        f"Pack {p.path.parent.name} / Capture {p.path.stem}" for p in picks
    ]
    library = _library(_get(base + "/")[2].decode())
    assert {f: r[1] for f, r in library.items()} == {
        f"{p.path.parent.name}/{p.path.name}": names[p.profile_id] for p in profiles
    }
    # 확인 필요 줄: 이름, 그리고 판단 단서(종류 · 고역 기울기 · 캐비넷 울림 흔적)를 일반어로
    judg = pipeline.gate0_judgments(store, profiles)
    m = {pid: judg[pid].measurement for pid in review}
    assert [(pid, name, meta) for pid, _, name, meta, _ in _rows(_gate0(base))] == [
        (
            pid,
            names[pid],
            [
                *([KIND_SHOWN[by_id[pid].label]] if by_id[pid].label else []),
                f"고역 기울기 {m[pid].slope_db_per_oct:.1f} dB/oct",
                f"캐비넷 울림 흔적 {m[pid].cep_peak_db:.1f} dB",
            ],
        )
        for pid in review
    ]
    full = _rows(_get(base + ALL_TAB)[2].decode())
    assert [(pid, name) for pid, _, name, _, _ in full] == [(pid, names[pid]) for pid in usable]


class _Parsed(HTMLParser):
    """글자 조각(앞뒤 공백 뺌)과 (태그, 속성, 값). 엔티티는 풀린다.

    이스케이프되지 않은 꺾쇠는 태그로 읽혀 글자에서 빠지고, 따옴표는 속성 값을 끊는다.
    """

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.texts: list[str] = []
        self.attrs: list[tuple[str, str, str | None]] = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.attrs += [(tag, k, v) for k, v in attrs]

    def handle_data(self, data):
        if data.strip():
            self.texts.append(data.strip())


def test_capture_names_from_tone3000_and_tags_stay_text_on_every_screen(app):
    """톤 제목·캡처 이름(TONE3000)과 태그 이름(에이전트)은 바깥 글자다.

    꺾쇠·따옴표·&가 어느 화면에서든 글자와 속성 값으로 그대로 보인다.
    """
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    by_id = {p.profile_id: p for p in pipeline.list_profiles(store)}
    review, usable = _review_ids(store), _ids(store)
    raw = "<i>\"x\" & 'y'</i>"
    picks = [by_id[review[0]], by_id[usable[0]]]
    for folder in {p.path.parent for p in picks}:
        (folder / "tone.json").write_text(json.dumps({"title": raw, "id": 7}))
        stems = [p.path.stem for p in picks if p.path.parent == folder]
        (folder / "models.json").write_text(json.dumps({s: f"{raw} #{s}" for s in stems}))
    tagged = usable[1]
    store.write_state("tags", {tagged: {"label": f"{raw} tag", "tags": [_tag(BLUES, "계열")]}})
    names = ranking.display_names(store, list(by_id.values()))
    assert [names[pid] for pid in (review[0], usable[0], tagged)] == [
        *(f"{raw} / {raw} #{p.path.stem}" for p in picks),
        f"{raw} tag",
    ]
    # 톤 제목은 그 폴더의 캡처 모두에 붙는다
    hostile = [pid for pid in by_id if raw in names[pid]]
    root = pipeline.library_dir(store)

    def file_of(pid):
        return by_id[pid].path.relative_to(root).as_posix()

    def players(ids):
        return [
            (tag, attr, value)
            for pid in ids
            for tag, attr, value in [
                ("button", "data-name", names[pid]),
                ("button", "aria-label", f"재생: {names[pid]}"),
            ]
        ]

    on_review = [pid for pid in review if pid in hostile]
    on_usable = [pid for pid in usable if pid in hostile]
    want = {
        "/": (
            hostile,
            [("tr", "data-name", f"{names[pid]} {file_of(pid)}".lower()) for pid in hostile],
        ),
        "/gate0": (on_review, players(on_review)),
        ALL_TAB: (on_usable, players(on_usable)),
        # 서열 표 줄과 후보 줄에 한 번씩
        BLUES_TAB: ([tagged, tagged], players([tagged])),
    }
    for url, (texts, attrs) in want.items():
        page = _Parsed(_get(base + url)[2].decode())
        assert (
            Counter(t for t in page.texts if raw in t),
            Counter(a for a in page.attrs if a[2] and raw.lower() in a[2].lower()),
        ) == (Counter(names[pid] for pid in texts), Counter(attrs)), url


def _gate0(base, query=""):
    return _get(f"{base}/gate0{query}")[2].decode()


def _error(url):
    """화면(GET)의 오류: (상태, 사유). 오류도 HTML 화면이고 사유는 글자로 한 번 나온다."""
    status, ctype, body = _get(url)
    (reason,) = re.findall(r'<p class="err">([^<]*)</p>', body.decode())
    assert ctype == web.HTML_TYPE
    return status, html_lib.unescape(reason)


# --- Gate 0 기준 예시 ---

REF_META = {
    "amp": [
        ("a_plexi.nam", {"name": "Plexi  1959 Lead", "gear_make": "Marshall", "gain": 0.6}),
        ("b_null.nam", {"gear_make": "T3K-Null", "gear_model": "T3K-Null"}),  # 이름이 없다
    ],
    "amp_cab": [("twin.nam", {"name": "Twin 2x12", "gear_make": "Fender"})],
}
REF_CAB = "앰프 전용 캡처 + 캐비넷 IR(합성)"
IR_NOTE = "모든 소리는 기준 캐비넷 IR을 한 번 거칩니다"
# 기준 예시 안내: 재생기마다 어떻게 들리는지와 그것이 판단 단서라는 것
REF_NOTES = [
    "앰프 전용 캡처는 보통의 앰프 소리입니다.",
    "풀 리그 캡처와 합성은 캐비넷이 두 번 걸려 먹먹합니다. 이 먹먹함이 판단 단서입니다.",
]
# '확인 필요' 설명: 무엇을 확인하는지와 저장 방식 → 두 버튼의 뜻 → 수치 읽는 법
REVIEW_HELP = [
    "엔진이 캐비넷이 들었는지 가르지 못한 캡처입니다. 듣고 고르면 바로 저장됩니다.",
    "고역이 가파르게 떨어질수록(고역 기울기가 더 큰 음수), 캐비넷 울림 흔적이 클수록 "
    "캐비넷일 가능성이 큽니다.",
]
REVIEW_BUTTONS = {
    "앰프 전용": "캐비넷이 없습니다. 추천 대상에 넣습니다.",
    "캐비넷 포함": "캐비넷이 들어 있습니다. 추천에서 뺍니다.",
}


def _h2(html):
    """`<h2>` 제목들(개수 표시는 뺀다)."""
    return [re.sub(r" ?<span[^>]*>.*?</span>", "", t) for t in re.findall(r"<h2>(.*?)</h2>", html)]


def _card(html, title):
    """제목이 `title`로 시작하는 카드: 제목 뒤부터 그 카드 끝까지."""
    return html.split(f"<h2>{title}")[1].split("</section>")[0]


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

    앰프 → IR들(순서대로) → TARGET_LUFS 맞춤 → 피크가 0 dBFS를 넘으면 전체를 줄인다.
    픽스처에는 입력 기준이 없어 입력 이득이 없다.
    """
    nf = read_nam(nam_path, nam_path.parent)
    x, _ = sf.read(di_path, dtype="float32")
    y = runner.run(runner.load_submodel(dict(nf.submodels)[1.0]), x).astype(np.float64)
    for path in ir_paths:
        y = fftconvolve(y, sf.read(path, dtype="float64")[0])
    y *= 10 ** ((render.TARGET_LUFS - pyln.Meter(48000).integrated_loudness(y)) / 20)
    return (y / max(1.0, np.abs(y).max())).astype(np.float32)


def test_gate0_says_so_when_nothing_needs_review(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    review = _review_ids(store)
    assert len(review) >= 1  # 픽스처에 확인할 캡처가 있어야 비우는 의미가 있다
    for pid in review:
        assert _post(base + "/gate0/decide", {"profile_id": pid, "decision": "pass"})[0] == 303
    html = _gate0(base)
    after = _card(html, "확인 필요")
    assert (_texts(after, "p"), _srcs(after)) == ([*REVIEW_HELP, "확인할 캡처가 없습니다."], [])
    assert re.findall(r"<(ul|ol)[ >]", after) == []  # 빈 목록 대신 위 한 줄
    assert re.findall(r'<h2>확인 필요 <span class="n">(\d+)</span></h2>', html) == ["0"]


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
    assert (status, _h2(html)) == (200, ["확인 필요"])
    assert _srcs(html) == [f"/audio/{pid}?di=di" for pid in _review_ids(store)]
    # 무엇을 확인하는지와 두 버튼의 뜻이 제목과 목록 사이에 나온다
    card = _card(html, "확인 필요")
    help_html = card.split('<ol class="rows">')[0]
    assert _texts(help_html, "p") == REVIEW_HELP
    assert (
        dict(zip(_texts(help_html, "dt"), _texts(help_html, "dd"), strict=True)) == REVIEW_BUTTONS
    )
    assert list(REVIEW_BUTTONS) == re.findall(r">([^<]*)</button>", card)[-2:]  # 버튼 글자 그대로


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
    html = _gate0(base, "?di=riff")
    assert _h2(html) == ["기준 예시", "확인 필요"]
    assert _srcs(html) == [
        *_ref_srcs(kinds, cab_ir, "riff"),
        *[f"/audio/{pid}?di=riff" for pid in review],
    ]
    section = _card(html, "기준 예시")
    head = section.split('<div class="refs">')[0]
    assert (_texts(head, "p"), section.count("<table")) == (REF_NOTES, 0)


def test_gate0_reference_section_names_each_example_and_leaves_the_review_list_alone(app):
    store, entries, base, tmp_path = app
    _configure_audio(store, tmp_path)
    before = _gate0(base)
    review = _review_ids(store)
    assert before.count('name="profile_id"') == len(review) >= 1
    _write_refs(store)
    html = _gate0(base)
    # 옆 막대의 클립 고르기 다음, 확인 필요 항목 위
    assert (
        html.index('<form class="clip"')
        < html.index("<h2>기준 예시</h2>")
        < html.index("<h2>확인 필요")
    )
    head, cards = _card(html, "기준 예시").split('<div class="refs">')
    assert _texts(head, "p") == REF_NOTES  # 안내 → 예시 카드
    # 파일 이름마다 카드 하나: 위 칸은 앰프 전용 캡처, 아래 칸은 풀 리그 캡처. 캡처 이름은 함께
    assert _texts(cards, "article") == [
        f"a_plexi 앰프 전용 캡처 Plexi 1959 Lead {REF_CAB} 예시 없음",
        f"b_null 앰프 전용 캡처 {REF_CAB} 예시 없음",  # 이름이 없다
        "twin 예시 없음 풀 리그 캡처(Amp + Cab) Twin 2x12",
    ]
    assert re.findall(r"<(ul|ol)([^>]*)>", html) == [("ol", ' class="rows"')]
    # 예시는 라이브러리 밖이다: 확인 필요 항목·라이브러리 표는 그대로
    items = html.split("<h2>확인 필요")[1]
    assert (_review_ids(store), items) == (review, before.split("<h2>확인 필요")[1])
    assert re.findall(r'name="profile_id" value="(\w+)"', html) == review
    assert re.findall(r'name="di" value="([^"]*)"', html) == ["di"] * len(review)
    assert _get(base + "/")[2].decode().count("<tr data-status=") == len(entries)


def test_gate0_reference_cards_pair_the_two_captures_of_one_amp_by_file_name(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    metas = {
        "amp": [("x.nam", {"name": "X amp"}), ("y.nam", {"name": "Y amp"})],
        "amp_cab": [("y.nam", {"name": "Y rig"}), ("z&co.nam", {"name": "Z <rig>"})],
    }
    _write_refs(store, metas=metas)
    section = _card(_gate0(base), "기준 예시")
    # 이름순이라 두 폴더의 순서가 같다. 파일 이름·캡처 이름의 글자는 이스케이프한다
    assert _texts(section, "h3") == ["x", "y", "z&amp;co"]
    assert _texts(section, "article") == [
        f"x 앰프 전용 캡처 X amp {REF_CAB} 예시 없음",
        f"y 앰프 전용 캡처 Y amp {REF_CAB} 풀 리그 캡처(Amp + Cab) Y rig",
        "z&amp;co 예시 없음 풀 리그 캡처(Amp + Cab) Z &lt;rig&gt;",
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
        ("kind=amp&index=%C2%B2&cab=0", 400, "index는 0 이상 정수: '²'"),  # isdigit()만 참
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
    section = _card(_gate0(base), "기준 예시")  # 화면은 뜬다 — 읽지 못한 예시는 이름만 보인다
    assert _texts(section, "article")[-1] == "twin 예시 없음 풀 리그 캡처(Amp + Cab)"
    status, _, body = _get(f"{base}/gate0-ref-audio?kind=amp&index=0&cab=1")
    assert (status, "a_cab.wav" in body.decode()) == (409, True)
    status, _, body = _get(f"{base}/gate0-ref-audio?kind=amp_cab&index=0&cab=0")
    assert (status, "twin.nam" in body.decode()) == (409, True)
    assert store.read_state("listening") is None


# ---- 추천 탭(/archetypes): 엔진의 요구사항 기준 서열(state/tags.json) ----


def _group_sections(html):
    """본문의 `<h2>` 구역들: [(제목, 구역 HTML)]. 제목의 개수 표시는 뺀다.

    아키타입 탭은 그 아키타입의 이름, 전체 탭과 태그가 없는 화면은 '후보'다.
    """
    main = html.split('<main id="main">')[1].split("</main>")[0]
    parts = re.split(r"<h2>(.*?)</h2>", main)[1:]
    titles = [re.sub(r" ?<span[^>]*>.*?</span>", "", t) for t in parts[0::2]]
    return list(zip(titles, parts[1::2], strict=True))


def _tabs(html):
    """탭 줄: [(이름, 개수, 링크 — 지금 보는 탭은 링크가 아니라 "")]. 탭 줄이 없으면 []."""
    row = "".join(re.findall(r'<nav class="tabs"[^>]*>(.*?)</nav>', html, re.S))
    found = re.findall(
        r'<(?:span class="tab" aria-current="page"|a class="tab" href="([^"]*)")>'
        r'([^<]*)<span class="n">(\d+)</span>',
        row,
    )
    return [(text, n, html_lib.unescape(href)) for href, text, n in found]


BLUES, CLEAN = "Blues_EoB_Vocal", "Clean_Glassy_Funk"
BLUES_TAB = f"/archetypes?archetype={BLUES}"
CLEAN_TAB = f"/archetypes?archetype={CLEAN}"
ALL_TAB = "/archetypes?all=1"
ORDER_NOTE = "순서는 등급(기준 앰프 &gt; 같은 계열 &gt; 일부만 맞음)이 먼저, 그다음 점수입니다."
TIER_SHOWN = {"핵심": "기준 앰프", "계열": "같은 계열", "약함": "일부만 맞음"}  # 저장 값 → 화면
CHART_NOTE = "위쪽 후보가 아키타입 특징마다 전체 후보 중 어디에 있는지 봅니다."


def _tag(archetype, tier, why="근거"):
    return {"archetype": archetype, "tier": tier, "why": why}


def _mid_sound(db: float) -> np.ndarray:
    """Blues 아키타입 특징 중 700 Hz~1 kHz 미드만 다른 소리(나머지 항목은 모두 같다)."""
    edges = dsp.erb_band_edges()
    centers = np.sqrt(edges[:-1] * edges[1:])
    v = np.zeros(len(features.NAMES))
    lin = np.zeros(len(centers))
    lin[(centers >= 620) & (centers <= 1000)] = db
    v[features.BLOCKS["lin"]] = lin
    return v


def _defects(store):
    return pipeline.qtech_defects(store, pipeline.list_profiles(store))


def _want_row(r, quality):
    """서열 한 줄: (id, 순위, 이름, [등급, 점수, 기술 품질 또는 결함, 근거]).

    결함 캡처는 순위가 '—'이고 점수가 없다. 점수는 정렬에 쓴 자릿수 그대로 보인다.
    """
    return (
        r.profile_id,
        "—" if r.rank is None else str(r.rank),
        html_lib.escape(r.label),
        [
            TIER_SHOWN[r.tier],
            *([] if r.fit is None else [f"점수 {r.fit:.1f}"]),
            quality,
            *([html_lib.escape(r.why)] if r.why else []),
        ],
    )


def _stars(rows):
    """줄마다 골든 별의 상태('true'·'false'), 별이 없으면 None."""
    found = [re.findall(r'class="star" aria-pressed="(\w+)"', acts) for *_, acts in rows]
    return [star[0] if star else None for star in found]


def test_archetypes_page_shows_the_engine_ranking_one_archetype_per_tab(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    q = _usable(store)
    ids = list(q)
    a, b = ids[1], ids[0]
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
    assert [r.profile_id for r in want.rows] == [a, b]  # 미드가 큰 쪽이 위(서열은 test_ranking)
    # 탭을 고르지 않으면 첫 아키타입이다. 제목은 밑줄을 띄어 쓴 이름
    names = [x.name for x in archetypes.load(store)]
    shown = {"/archetypes": CLEAN_TAB, BLUES_TAB: BLUES_TAB, CLEAN_TAB: CLEAN_TAB, ALL_TAB: ALL_TAB}
    pages = {url: _get(base + url)[2].decode() for url in shown}
    assert {url: [title for title, _ in _group_sections(html)] for url, html in pages.items()} == {
        "/archetypes": [_arch(names[0])],
        BLUES_TAB: [_arch(BLUES)],
        CLEAN_TAB: [_arch(CLEAN)],
        ALL_TAB: ["후보"],
    }
    # 탭 줄: 아키타입 전부와 '전체'. 지금 보는 탭만 링크가 아니다
    counts = ranking.counts(store, _defects(store))
    tabs = [(_arch(n), str(counts[n]), f"/archetypes?archetype={n}") for n in names]
    tabs.append(("전체", str(len(ids)), ALL_TAB))
    assert {url: _tabs(html) for url, html in pages.items()} == {
        url: [(text, n, "" if tab == shown[url] else tab + "&di=di") for text, n, tab in tabs]
        for url in pages
    }
    # 탭 화면이 추천이다: 위쪽의 아키타입 목록과 /recommend 링크는 없다
    assert [html.count("/recommend") + html.count("<ul") for html in pages.values()] == [0] * 4
    bodies = {url: _group_sections(html)[0][1] for url, html in pages.items()}
    blues, full = bodies[BLUES_TAB], bodies[ALL_TAB]
    # 설명 → 후보·골든 수 → 그림 안내 → 순서 규칙 → 점수의 뜻. 한 줄에 한 사실
    described = html_lib.escape(archetypes.get(store, BLUES).description)
    assert _texts(blues, "p") == [
        described,
        "후보 2 · 골든 0",
        CHART_NOTE,
        ORDER_NOTE,
        f"점수는 {' · '.join(want.terms)}에서 후보 중 위치(%)의 평균입니다. "
        "귀로 확인한 값이 아닙니다.",
    ]
    # 서열 줄: 순위·이름, 등급·점수·기술 품질·등급의 근거
    rows = _rows(blues)
    assert [row[:4] for row in rows] == [
        _want_row(r, f"기술 품질 {q[r.profile_id]:.1f}") for r in want.rows
    ]
    assert [row[3][-1] for row in rows] == ["Dumble &amp; co", "근거"]
    assert _srcs(blues) == [f"/audio/{a}?di=di", f"/audio/{b}?di=di"]
    assert re.findall(r'name="(profile_id|archetype)" value="([^"]*)"', blues) == [
        ("profile_id", a),
        ("archetype", BLUES),
        ("profile_id", b),
        ("archetype", BLUES),
    ]
    assert (blues.count("<select"), _stars(rows)) == (0, ["false", "false"])
    # 전체 탭은 라이브러리 전부를 아키타입 고르는 칸과 함께 보여 준다
    assert _srcs(full) == [f"/audio/{pid}?di=di" for pid in ids]
    assert (full.count("<select"), full.count("<button>골든 지정</button>")) == (len(ids),) * 2


def test_a_golden_stays_in_the_ranking_as_a_mark_and_its_rank_is_shown(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    a, b = _ids(store)[:2]
    set_features(store, a, _mid_sound(2.0))
    set_features(store, b, _mid_sound(1.0))
    tags = {p: {"label": p[:4], "tags": [_tag(BLUES, "계열")]} for p in (a, b)}
    store.write_state("tags", tags)
    assert _post(base + "/golden", {"archetype": BLUES, "profile_id": b})[0] == 303
    assert [g.profile_id for g in archetypes.get(store, BLUES).goldens] == [b]
    ((title, blues),) = _group_sections(_get(base + BLUES_TAB)[2].decode())
    # 골든은 목록에서 빠지지 않는다: 같은 자리에 남고 별만 켜진다
    assert (title, _srcs(blues), _stars(_rows(blues))) == (
        _arch(BLUES),
        [f"/audio/{a}?di=di", f"/audio/{b}?di=di"],
        ["false", "true"],
    )
    want = ranking.rank(store, BLUES, _defects(store))
    assert [r.rank for r in want.rows if r.golden] == [2]
    assert _texts(blues, "p")[1] == "후보 2 · 골든 1 · 골든의 순위 2"
    # 태그가 없는 캡처도 '전체' 탭에서 골든이 될 수 있다 — 서열에는 없으니 그 수를 알린다
    untagged = _ids(store)[2]
    assert _post(base + "/golden", {"archetype": BLUES, "profile_id": untagged})[0] == 303
    ((_, blues),) = _group_sections(_get(base + BLUES_TAB)[2].decode())
    notes = _texts(blues, "p")
    assert (notes[1], notes[-1]) == (
        "후보 2 · 골든 2 · 골든의 순위 2",
        "순위에 없는 골든 1개는 이 아키타입의 태그가 없습니다.",
    )
    assert _srcs(blues) == [f"/audio/{a}?di=di", f"/audio/{b}?di=di"]


def test_the_star_marks_and_unmarks_a_golden(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    a = _ids(store)[0]
    store.write_state("tags", {a: {"label": "x", "tags": [_tag(BLUES, "계열")]}})

    def shown():
        ((_, blues),) = _group_sections(_get(base + BLUES_TAB)[2].decode())
        goldens = [g.profile_id for g in archetypes.get(store, BLUES).goldens]
        return _stars(_rows(blues)), blues.count('name="remove" value="1"'), goldens

    assert shown() == (["false"], 0, [])
    form = {"archetype": BLUES, "profile_id": a}
    back = (303, f"{BLUES_TAB}&di=di#c-{a}")  # 그 캡처의 줄로 돌아간다
    assert _post(base + "/golden", form) == back
    assert shown() == (["true"], 1, [a])  # 켜진 별은 누르면 해제하는 폼이다
    assert _post(base + "/golden", {**form, "remove": "1"}) == back
    assert shown() == (["false"], 0, [])
    # 해제 표시는 1만 받는다. 골든이 아닌 것을 해제하면 사유를 알린다
    status, text = _post(base + "/golden", {**form, "remove": "yes"})
    assert (status, text) == (400, "remove는 1이거나 없어야 한다: 'yes'")
    assert shown() == (["false"], 0, [])
    status, text = _post(base + "/golden", {**form, "remove": "1"})
    assert (status, f"골든이 아니다: {a}" in text) == (409, True)


def test_ranking_tab_lists_a_defect_capture_last_with_its_reason_and_no_button(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    ids = _ids(store)
    ok, bad = ids[:2]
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
    rows = _rows(blues)
    assert [row[:4] for row in rows] == [
        _want_row(want.rows[0], f"기술 품질 {_usable(store)[ok]:.1f}"),
        (bad, "—", "bad", ["기준 앰프", f"결함: {DEFECT_SHOWN['tail_dropout_ratio']}", "근거"]),
    ]
    assert _stars(rows) == ["false", None]  # 결함 캡처에는 별이 없다
    assert _srcs(blues) == [f"/audio/{pid}?di=di" for pid in (ok, bad)]  # 결함 캡처도 들어 본다
    ((_, full),) = _group_sections(_get(base + ALL_TAB)[2].decode())
    left = [pid for pid in ids if pid != bad]
    assert _ids(store) == left
    assert _srcs(full) == [f"/audio/{pid}?di=di" for pid in left]  # 전체 목록에는 없다
    # 폼을 직접 보내도 골든이 되지 않는다
    status, text = _post(base + "/golden", {"archetype": BLUES, "profile_id": bad})
    assert (status, "결함: tail_dropout_ratio" in text) == (409, True)
    assert archetypes.get(store, BLUES).goldens == []


def test_archetype_tab_survives_a_clip_change_and_a_golden_post(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    ids = _ids(store)
    a, b = ids[:2]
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
        url: re.findall(r'<form class="clip" method="get" action="/archetypes">(.*?)<label', html)
        for url, html in pages.items()
    } == {url: [f'<input type="hidden" name="{k}" value="{v}">'] for url, (k, v) in keep.items()}
    # 지정 폼: 아키타입 탭은 아키타입이 정해져 있고, 전체 탭은 돌아올 탭을 함께 보낸다
    mark = '<input type="hidden" name="all" value="1">'
    assert {url: html.count(mark) for url, html in pages.items()} == {
        "/archetypes": 0,
        BLUES_TAB: 0,
        ALL_TAB: 1 + len(ids),
    }
    form = {"archetype": CLEAN, "profile_id": a, "di": "riff"}
    assert _post(base + "/golden", form) == (303, f"{CLEAN_TAB}&di=riff#c-{a}")
    form = {"archetype": BLUES, "profile_id": b, "all": "1"}
    assert _post(base + "/golden", form) == (303, f"{ALL_TAB}&di=di#c-{b}")


@pytest.mark.parametrize("tags", [None, {}])
def test_archetypes_page_without_tags_lists_every_capture_and_shows_no_tabs(app, tags):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    if tags is not None:
        store.write_state("tags", tags)
    ids = _ids(store)
    items = archetypes.load(store)
    # 골든을 지정하고 돌아오는 주소(?archetype=)도 같은 화면이다
    for url in ("/archetypes", CLEAN_TAB):
        status, _, body = _get(base + url)
        html = body.decode()
        assert (status, [title for title, _ in _group_sections(html)]) == (200, ["후보"])
        # '.tabs{'는 스타일시트에만 있다 — 탭 요소는 없다
        tab_rules = web._STYLE.count(".tabs{")
        assert (_tabs(html), html.count(".tabs{"), html.count('class="tabs"')) == ([], tab_rules, 0)
        assert _srcs(html) == [f"/audio/{pid}?di=di" for pid in ids]
        # 탭이 없을 때만 아키타입 목록을 보여 준다(링크 없음)
        top = html.split('<ul class="arch-list">')[1].split("</ul>")[0]
        assert _texts(top, "li") == [
            html_lib.escape(f"{_arch(x.name)} {x.description} 골든 0") for x in items
        ]
        assert top.count("<a ") == 0
    assert _error(base + "/archetypes?archetype=No_Such") == (404, "없는 아키타입: No_Such")


def test_archetype_tab_without_candidates_is_an_empty_list_with_its_notes(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    archetypes.add(store, "Britpop_Wall", "Oasis")  # 아키타입 특징이 없는 새 아키타입
    pid = _ids(store)[0]
    store.write_state("tags", {pid: {"label": "x", "tags": [_tag(BLUES, "계열")]}})
    ((title, body),) = _group_sections(
        _get(base + "/archetypes?archetype=Britpop_Wall")[2].decode()
    )
    assert (title, _texts(body, "li"), _srcs(body)) == ("Britpop Wall", [], [])
    assert _texts(body, "p") == [
        "Oasis",
        "후보 0 · 골든 0",
        ORDER_NOTE,
        "이 아키타입은 소리 점수가 없습니다.",
        "이 아키타입에 든 캡처가 없습니다.",
    ]
    assert (body.count("<table"), body.count("<svg")) == (0, 0)  # 특징이 없으면 표도 없다


def test_ranking_tab_skips_tags_of_captures_that_left_the_library_and_says_so(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    pid = _ids(store)[0]
    tags = {p: {"label": p[:4], "tags": [_tag(BLUES, "계열")]} for p in (pid, "f" * 64)}
    store.write_state("tags", tags)
    status, _, body = _get(base + BLUES_TAB)
    ((title, blues),) = _group_sections(body.decode())
    assert (status, title, _srcs(blues)) == (200, _arch(BLUES), [f"/audio/{pid}?di=di"])
    notes = _texts(blues, "p")
    assert (notes[1], notes[-1]) == (
        "후보 1 · 골든 0",
        "라이브러리 밖이거나 측정하지 않은 태그 1개는 건너뛰었습니다.",
    )


def test_archetypes_page_says_so_when_every_tag_points_outside_the_library(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    gone = {c * 64: {"label": c, "tags": [_tag(BLUES, "계열")]} for c in "ef"}
    store.write_state("tags", gone)
    html = _get(base + "/archetypes")[2].decode()
    # 쓸 태그가 없으니 탭은 없다. 태그가 무시됐다는 것은 알린다
    assert (_tabs(html), [title for title, _ in _group_sections(html)]) == ([], ["후보"])
    notes = [n for n in _texts(html, "p") if "태그" in n]
    n = len(gone)
    assert notes == [
        f"태그가 붙은 캡처 {n}개 모두 라이브러리 밖이거나 측정하지 않아 건너뛰었습니다."
    ]


def test_pages_name_unmeasured_captures_as_the_cause_and_stay_up(app):
    # 머지 직후처럼 결과가 낡으면: 화면은 뜨고, 원인(측정 안 됨)을 한 줄로 알린다
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    store.write_state("tags", {_ids(store)[0]: {"label": "x", "tags": [_tag(BLUES, "계열")]}})
    n = drop_result_inputs(store)
    line = f"측정하지 않은 캡처 {n}개는 다시 측정할 때까지 순위와 점수에서 빠집니다."
    got = {page: _get(base + page) for page in ("/", "/archetypes", "/gate0")}
    shown = {page: (r[0], _texts(r[2].decode(), "p").count(line)) for page, r in got.items()}
    assert shown == dict.fromkeys(got, (200, 1))
    notes = [n for n in _texts(got["/archetypes"][2].decode(), "p") if "태그" in n]
    assert notes == ["태그가 붙은 캡처 1개 모두 라이브러리 밖이거나 측정하지 않아 건너뛰었습니다."]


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
        status, reason = _error(base + url)
        assert (status, message in reason) == (409, True)


# ---- 서열 표 + 항목마다 띠(2026-12-02 사용자 승인 설계) ----

STRIP_W, STRIP_H = 150, 102
# 줄 이름 → (점 클래스, 줄 위, 줄 아래). 태그 없음은 다른 아키타입에 있는지로 두 줄
LANES = {
    "기준 앰프": ("1", 0, 18),
    "같은 계열": ("2", 18, 36),
    "일부만 맞음": ("3", 36, 57),
    "다른 아키타입": ("0", 57, 87),
    "어느 아키타입에도 없음": ("4", 87, 102),
}
DOT = {"1": "1.7", "2": "1.7", "3": "1.7", "0": "1.3", "4": "1.3"}
SHOW = {"핵심": 5, "계열": 3, "약함": 3}
TABLE_ROW = (
    r'<tr data-pid="([0-9a-f]+)"( class="on")?><td><button [^>]*>(\d+)</button> ([^<]*)</td>'
    r"<td>([^<]*)</td>(.*?)</tr>"
)


def _strips(html):
    return re.findall(
        r'<svg class="strip" width="(\d+)" height="(\d+)"[^>]*>(.*?)</svg>', html, re.S
    )


def _x(values, pid):
    """띠의 가로 위치: 양 끝 5px을 남기고 1~99% 구간을 편다. 그 밖의 값은 가장자리."""
    lo, hi = np.percentile(list(values.values()), [1, 99])
    v = values[pid]
    if v < lo or v > hi:
        return 5.0 if v < lo else STRIP_W - 5.0
    if hi == lo:
        return STRIP_W / 2
    return round(5 + (STRIP_W - 10) * (v - lo) / (hi - lo), 1)


def _out(values, pid):
    lo, hi = np.percentile(list(values.values()), [1, 99])
    return " out" if not lo <= values[pid] <= hi else ""


def _lane(sp, pid):
    if sp.tiers[pid] is not None:
        return TIER_SHOWN[sp.tiers[pid]]
    return "어느 아키타입에도 없음" if pid in sp.nowhere else "다른 아키타입"


def _leads(html):
    found = re.findall(r'<div class="lead"[^>]*>(.*?)</div>', html, re.S)
    return [(" ".join(re.sub(r"<[^>]+>", " ", x).split()), 'class="warn"' in x) for x in found]


def _want_lead(strip, n_core):
    if n_core == 0:
        return ("기준 앰프 없음", False)
    if strip.core_lead is None:
        return ("기준 앰프 우위 —", False)
    few = " 기준 앰프 적음" if n_core < 5 else ""  # 띠 폭에서 낱말이 끊기지 않게 줄을 바꾼다
    lead = f"기준 앰프 우위 {strip.core_lead:.0f}%{few}"
    return (lead, round(strip.core_lead) < 50)  # 보이는 수로


def test_archetype_tab_shows_a_ranking_table_with_a_strip_per_signature_term(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    ids = _ids(store)
    tiers = ["핵심"] * 7 + ["계열"] * 4 + ["약함"] * 4
    bad = ids[0]  # 핵심이지만 결함 캡처 — 표와 띠에 없다
    set_qtech_raw(store, bad, tail_dropout_ratio=qtech.FAIL_LINE["tail_dropout_ratio"])
    for i, pid in enumerate(ids[: len(tiers)]):
        set_features(store, pid, _mid_sound(float(i % 6)))
    tags = {
        p: {"label": f"amp <{i}>", "tags": [_tag(BLUES, t)]}
        for i, (p, t) in enumerate(zip(ids, tiers, strict=False))
    }
    elsewhere = ids[len(tiers) : len(tiers) + 3]  # Blues 태그는 없고 다른 아키타입에만 있다
    tags |= {p: {"label": "o", "tags": [_tag(CLEAN, "계열")]} for p in elsewhere}
    tags[ids[len(tiers) + 3]] = {"label": "n", "tags": []}  # 어느 아키타입에도 안 맞음
    store.write_state("tags", tags)
    html = _get(base + BLUES_TAB)[2].decode()
    ((_, blues),) = _group_sections(html)
    want = ranking.rank(store, BLUES, _defects(store))
    sp = ranking.spread(store, BLUES, _defects(store))
    scored = {t: [r for r in want.rows if r.tier == t and r.fit is not None] for t in SHOW}
    shown = [r for t, k in SHOW.items() for r in scored[t][:k]]
    cols = 2 + len(sp.strips)
    # 머리 첫 줄 = 등급 이름과 띠(위 맞춤 규칙이 가리키는 줄), 둘째 줄 = 항목 이름
    head = re.findall(r"<thead>(.*?)</thead>", blues, re.S)[0]
    assert re.findall(r"<tr><th>(<svg class=.lanes.|캡처)", head) == ['<svg class="lanes"', "캡처"]
    # 등급마다 머리 줄과 위 몇 개(핵심 5, 계열·약함 3)
    assert re.findall(r'<tr class="g"><td colspan="(\d+)">([^<]*)</td></tr>', blues) == [
        (str(cols), f"{TIER_SHOWN[t]} {len(scored[t])} · 위 {k}개") for t, k in SHOW.items()
    ]
    # 행: 순위(띠 번호 단추)·이름·점수·항목별 후보 내 백분위. 첫 행은 처음부터 띠에 표시된다
    rows = re.findall(TABLE_ROW, blues, re.S)
    assert [(pid, on, n, label, fit) for pid, on, n, label, fit, _ in rows] == [
        (
            r.profile_id,
            ' class="on"' if i == 0 else "",
            str(r.rank),
            html_lib.escape(r.label),
            f"{r.fit:.1f}",
        )
        for i, r in enumerate(shown)
    ]
    assert [re.findall(r'<td class="c" style="[^"]*">(\d+)</td>', c) for *_, c in rows] == [
        [f"{p:.0f}" for p in r.term_pct] for r in shown
    ]
    (table,) = re.findall(r'<table class="rank">.*?</table>', blues, re.S)
    assert re.findall(r'aria-pressed="(true|false)"', table) == ["true"] + ["false"] * (
        len(shown) - 1
    )
    # 열 이름 = 아키타입 특징 항목(Metric 이름 작게). 마우스를 올리면 어떻게 들어 보면 되는지 나온다
    assert re.findall(
        r'<th><span class="tip" title="([^"]*)">([^<]*)</span><br><small>([^<]*)</small></th>',
        blues,
    ) == [
        (
            web.DESCRIPTOR_INFO[s.descriptor][1],
            html_lib.escape(s.label),
            web.DESCRIPTOR_INFO[s.descriptor][0],
        )
        for s in sp.strips
    ]
    # 줄 이름: 결함 없는 Gate 0 통과 캡처를 줄마다 센다(탭 수와 달리 결함 캡처는 빠진다)
    lane = {pid: _lane(sp, pid) for pid in sp.tiers}
    n = {k: list(lane.values()).count(k) for k in LANES}
    assert re.findall(r'<text x="100%"[^>]*>([^<]*)</text>', blues) == [
        f"{k} {n[k]}" for k in LANES
    ]
    assert (n["기준 앰프"], n["다른 아키타입"], ranking.counts(store, _defects(store))[BLUES]) == (
        tiers.count("핵심") - 1,  # bad
        len(elsewhere),
        len(tiers),
    )
    strips = _strips(blues)
    assert [(w, h) for w, h, _ in strips] == [(str(STRIP_W), str(STRIP_H))] * len(sp.strips)
    # 줄 바탕은 하나 걸러 칠한다: 첫째·셋째·다섯째 줄
    shaded = [(top, bottom - top) for _, top, bottom in list(LANES.values())[::2]]
    for _, _, svg in strips:
        found = re.findall(r'<rect class="lane" x="0" y="(\d+)" width="\d+" height="(\d+)"/>', svg)
        assert [(int(y), int(h)) for y, h in found] == shaded
    # 기준 앰프 우위 툴팁은 아래 두 줄을 합쳐 센다
    n_none = n["다른 아키타입"] + n["어느 아키타입에도 없음"]
    assert set(re.findall(r'<div class="lead" title="([^"]*)">', blues)) == {
        f"기준 앰프 {n['기준 앰프']}개가 아래 두 줄 {n_none}개보다 오른쪽에 있을 확률"
    }
    y_of = {k: (top, bottom) for k, (_, top, bottom) in LANES.items()}
    for (_, _, svg), s in zip(strips, sp.strips, strict=True):
        dots = re.findall(
            r'<circle cx="([\d.]+)" cy="([\d.]+)" r="([\d.]+)" class="d(\d)( out)?"/>', svg
        )
        # 점 하나 = 캡처 하나, 줄 안에, 가로는 값(오른쪽이 잘 맞음). 1~99% 밖은 가장자리 빈 고리
        assert sorted((k, float(x), out) for x, _, _, k, out in dots) == sorted(
            (LANES[lane[pid]][0], _x(s.values, pid), _out(s.values, pid)) for pid in sp.tiers
        )
        assert sorted(out for *_, out in dots)[-1] == " out"  # 픽스처에도 범위 밖 값이 있다
        cls = {c: k for k, (c, _, _) in LANES.items()}
        assert all(
            y_of[cls[k]][0] < float(y) < y_of[cls[k]][1] and r == DOT[k] for _, y, r, k, _ in dots
        )
        # 표의 행마다 숨긴 번호 표시가 있고, 그 캡처의 점 위치에 있다
        pins = re.findall(
            r'<g class="pin( on)?" data-pid="([0-9a-f]+)">.*?<circle cx="([\d.]+)"[^>]*/>'
            r"<text[^>]*>(\d+)</text></g>",
            svg,
            re.S,
        )
        assert pins == [
            (" on" if i == 0 else "", r.profile_id, f"{_x(s.values, r.profile_id)}", str(r.rank))
            for i, r in enumerate(shown)
        ]
    assert _leads(blues) == [_want_lead(s, n["기준 앰프"]) for s in sp.strips]
    assert re.findall(r'<div class="note">([^<]*)</div>', blues) == STRIP_LEGEND
    assert html.count("<script>") == 1


STRIP_LEGEND = [
    "띠는 결함 없는 앰프 전용 캡처 전부입니다. 오른쪽일수록 잘 맞습니다.",
    "가로는 값의 1~99% 구간입니다. 빈 고리는 그 밖의 값으로, 가장자리에 둡니다.",
    "기준 앰프 우위는 기준 앰프가 아래 두 줄보다 오른쪽에 있을 확률입니다. 50%면 가르지 못합니다.",
    "칸은 후보 중 위치(%)입니다. 클수록 이 항목에 잘 맞습니다. 행을 누르면 띠에 번호가 표시됩니다.",
]


def test_strip_axis_ignores_the_far_ends_so_one_extreme_capture_does_not_squeeze_the_rest():
    values = {f"{i:064x}": float(i) for i in range(200)}
    far = "f" * 64
    values[far] = 1e6  # 다른 캡처보다 수천 배 큰 값 하나
    s = ranking.Strip("x", "mid750", values, None)
    pin = ranking.Ranked(1, far, "far", "핵심", "", 100.0, (100.0,), (), False)
    svg = web._strip(s, dict.fromkeys(values, "다른 아키타입"), [pin])
    # 범위 밖 캡처의 번호 표시도 점과 같이 가장자리에 붙는다
    assert re.findall(
        r'<g class="pin on" data-pid="f+"><rect x="([\d.]+)".*?<circle cx="([\d.]+)"', svg
    ) == [(f"{STRIP_W - 5.0 - 0.4:.1f}", f"{STRIP_W - 5.0}")]
    dots = re.findall(r'<circle cx="([\d.]+)" cy="[\d.]+" r="[\d.]+" class="d0( out)?"/>', svg)
    in_order = sorted(values, key=values.get)  # 한 줄 안에서는 넣은 순서(= 값 순서)로 그린다
    xs = {pid: (float(x), out) for pid, (x, out) in zip(in_order, dots, strict=True)}
    assert xs[far] == (STRIP_W - 5.0, " out")  # 오른쪽 끝에 빈 고리
    inner = sorted(x for x, out in xs.values() if not out)
    p5, p95 = np.percentile(inner, [5, 95])
    # 가운데 90%가 쓸 수 있는 폭(양 끝 5px 뺀 140px)의 85% 이상을 쓴다
    assert (p95 - p5) / (STRIP_W - 10) > 0.85


def test_ranking_table_is_left_out_when_every_capture_has_a_defect(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    passed = list(_defects(store))
    for pid in passed:
        set_qtech_raw(store, pid, tail_dropout_ratio=qtech.FAIL_LINE["tail_dropout_ratio"])
    store.write_state("tags", {passed[0]: {"label": "x", "tags": [_tag(BLUES, "핵심")]}})
    status, _, body = _get(base + BLUES_TAB)
    ((title, blues),) = _group_sections(body.decode())
    assert (status, title, blues.count("<table")) == (200, _arch(BLUES), 0)


@pytest.mark.parametrize(
    ("lead", "want"),
    [
        (49.6, ("기준 앰프 우위 50%", False)),
        (49.4, ("기준 앰프 우위 49%", True)),
        (50.0, ("기준 앰프 우위 50%", False)),
    ],
)
def test_core_lead_is_orange_only_when_the_shown_number_is_below_50(lead, want):
    assert _leads(web._lead(lead, 6, 10)) == [want]


def test_ranking_table_with_equal_values_and_no_scored_candidates(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    passed = list(_defects(store))
    for pid in passed:  # 모든 캡처의 소리가 같다
        set_features(store, pid, _mid_sound(0.0))
    bad = passed[0]  # 유일한 후보가 결함 캡처 — 점수 있는 행이 없다
    set_qtech_raw(store, bad, tail_dropout_ratio=qtech.FAIL_LINE["tail_dropout_ratio"])
    store.write_state("tags", {bad: {"label": "x", "tags": [_tag(BLUES, "핵심")]}})
    status, _, body = _get(base + BLUES_TAB)
    ((_, blues),) = _group_sections(body.decode())
    sp = ranking.spread(store, BLUES, _defects(store))
    assert status == 200
    assert re.findall(r'<tr class="g"><td colspan="\d+">([^<]*)</td></tr>', blues) == [
        "기준 앰프 0",
        "같은 계열 0",
        "일부만 맞음 0",
    ]
    assert re.findall(TABLE_ROW, blues, re.S) == []
    for _, _, svg in _strips(blues):  # 값이 모두 같으면 점은 모두 가운데, 번호 표시는 없다
        assert re.findall(r'<circle cx="([\d.]+)"[^>]*class="d(\d)"/>', svg) == [
            (f"{STRIP_W / 2}", "4")  # 태그가 하나도 없는 캡처 줄
        ] * len(sp.tiers)
        assert svg.count('class="pin') == 0
    assert _leads(blues) == [("기준 앰프 없음", False)] * len(sp.strips)


def test_signature_labels_are_escaped_in_the_ranking_table(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    label = "<b>\"mid\" & 'air'</b>"
    ranking.set_signature(
        store, BLUES, [{"label": label, "descriptor": "mid750", "prefer": "high"}]
    )
    pid = _ids(store)[0]
    store.write_state("tags", {pid: {"label": "x", "tags": [_tag(BLUES, "핵심")]}})
    ((_, blues),) = _group_sections(_get(base + BLUES_TAB)[2].decode())
    escaped = html_lib.escape(label)
    assert re.findall(r'<th><span class="tip" title="[^"]*">([^<]*)</span><br><small>', blues) == [
        escaped
    ]
    n = len(ranking.spread(store, BLUES, _defects(store)).tiers)
    assert re.findall(r'<svg class="strip"[^>]*aria-label="([^"]*)"', blues) == [
        f"{escaped}: 캡처 {n}개, 오른쪽이 잘 맞음"
    ]


@pytest.mark.parametrize("case", ["no_core", "few_core_low", "all_core"])
def test_core_lead_says_when_it_cannot_tell(app, case):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    ids = _ids(store)
    if case == "no_core":
        tags = {p: [_tag(BLUES, "계열")] for p in ids[:3]}
    elif case == "few_core_low":  # 핵심 둘이 미드가 가장 낮다 → 미드 항목에서 핵심 우위 0%
        for p in ids[:2]:
            set_features(store, p, _mid_sound(-40.0))
        tags = {p: [_tag(BLUES, "핵심")] for p in ids[:2]}
    else:  # 모두 핵심이면 비교할 태그 없음 캡처가 없다
        tags = {p: [_tag(BLUES, "핵심")] for p in ids}
    store.write_state("tags", {p: {"label": p[:4], "tags": t} for p, t in tags.items()})
    ((_, blues),) = _group_sections(_get(base + BLUES_TAB)[2].decode())
    sp = ranking.spread(store, BLUES, _defects(store))
    n_core = sum(v == "핵심" for v in sp.tiers.values())
    assert _leads(blues) == [_want_lead(s, n_core) for s in sp.strips]
    if case == "few_core_low":
        mid = next(i for i, s in enumerate(sp.strips) if s.descriptor == "mid750")
        assert _leads(blues)[mid] == ("기준 앰프 우위 0% 기준 앰프 적음", True)
        lead = re.findall(r'<div class="lead"[^>]*>(.*?)</div>', blues)[mid]
        assert lead == '기준 앰프 우위 <b class="warn">0%</b><br>기준 앰프 적음'


# ---- 안내(/guide): 전체 흐름과 용어 ----

GUIDE_STEPS = [  # (이름, 누가)
    ("준비", "사람"),
    ("측정", "엔진"),
    ("기준 잡기", "엔진"),
    ("캐비넷 확인", "사람"),
    ("결함 검사", "엔진"),
    ("태그", "에이전트"),
    ("추천", "엔진"),
    ("골든 표시", "사람"),
]
GUIDE_LINKS = {  # 화면이 있는 단계만 이름이 링크다
    "측정": "/",
    "캐비넷 확인": "/gate0",
    "추천": "/archetypes",
    "골든 표시": "/archetypes",
}
GUIDE_TERMS = [
    "프로파일",
    "앰프 전용 캡처",
    "풀 리그 캡처(Amp + Cab)",
    "기준 IR",
    "DI 클립",
    "입력 맞춤",
    "낮춰 재생",
    "캐비넷 확인",
    "기술 품질",
    "아키타입",
    "등급",
    "아키타입 특징",
    "Metric",
    "골든",
]


GUIDE_SUB = "수백 개의 앰프 캡처에서 원하는 톤에 가까운 것을 고르기까지의 순서입니다"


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
    server = web.make_server(store, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        html, steps = _guide(f"http://127.0.0.1:{server.server_address[1]}")
    finally:
        server.shutdown()
        server.server_close()
    assert [(_texts(li, "b")[0], _texts(li, "small")[0]) for li in steps] == GUIDE_STEPS
    assert _status(steps) == {
        "캐비넷 확인": "아직 없음",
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
    assert ("측정값" in what["결함 검사"], "귀로 들을 필요가 없습니다" in why["결함 검사"]) == (
        True,
        True,
    )


def test_guide_page_lists_the_flow_with_live_counts_and_writes_nothing(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    review = _review_ids(store)
    ids = _ids(store)
    for name, pid in [
        ("Blues_EoB_Vocal", ids[0]),
        ("Blues_EoB_Vocal", ids[1]),
        ("Clean_Glassy_Funk", ids[2]),
    ]:
        archetypes.set_golden(store, name, pid)
    tagged = {pid: {"label": pid[:4], "tags": []} for pid in ids[5:7]}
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
        "캐비넷 확인": f"확인 필요 {len(review)}개",
        "결함 검사": "결함 0개",
        "태그": f"캡처 {len(tagged)}개",
        "골든 표시": "골든 3개",
    }
    # 한 줄에 한 사실: 긴 문단·표가 없다(문단은 제목 아래 한 줄뿐)
    main = html.split('<main id="main">')[1].split("</main>")[0]
    assert (main.count("<table"), _texts(main, "p")) == (0, [GUIDE_SUB])
    # 단계마다 무엇을 하는지 한 줄, 왜 하는지 한 줄. 명령어는 싣지 않는다
    assert [len(re.findall(r'<div( class="why")?>', li)) for li in steps] == [2] * len(steps)
    assert [li.count('<div class="why">') for li in steps] == [1] * len(steps)
    assert (
        re.findall(r"<code>|calibrate|verify|evaluate|set-di|set-reference-ir|nam-map", main) == []
    )
    assert len(_texts(html, "dd")) == len(GUIDE_TERMS)
    # 선에 걸린 캡처가 생기면 그 개수가 나온다(Gate 0 pass만 센다)
    bad = [ids[3], ids[4]]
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
    assert (status["캐비넷 확인"], status["결함 검사"]) == ("아직 없음", "아직 없음")
    # 준비는 됐는데 상태 파일이 깨진 것은 '아직 없음'으로 덮지 않는다
    gate0_cal.write_text(saved)
    (store.state_dir / "labels.json").write_text("{not json")
    with pytest.raises(json.JSONDecodeError, match="property name") as broken:
        json.loads("{not json")
    assert _error(base + "/guide") == (409, str(broken.value))


def test_pages_work_with_an_old_qtech_spearman_record_and_leave_it_alone(app):
    store, entries, base, tmp_path = app
    sha = _configure_audio(store, tmp_path)
    old = {"kind": "qtech_spearman", "rho": 0.4, "n": 15, "ir_sha256": sha}
    store.write_state("listening", [old])
    # 없어진 단계가 남긴 표본 파일도 그대로 둔다
    sample = store.state_dir / "qtech_sample.json"
    sample.write_text('{"seed": 1, "profile_ids": [], "ir_sha256": "' + sha + '"}')
    archetypes.set_golden(store, "Blues_EoB_Vocal", _ids(store)[0])
    pages = ("/guide", "/", "/gate0", "/archetypes")
    assert [_get(base + page)[0] for page in pages] == [200] * len(pages)
    pid = by_name(entries)["cal-near"].profile_id
    assert _post(base + "/gate0/decide", {"profile_id": pid, "decision": "pass"})[0] == 303
    assert [r["kind"] for r in store.read_state("listening")] == [
        "qtech_spearman",
        "gate0_decision",
    ]
    assert store.read_state("listening")[0] == old
    assert sample.is_file()


def test_pages_work_with_leftovers_of_the_retired_recommendation_and_leave_them_alone(app):
    store, entries, base, tmp_path = app
    sha = _configure_audio(store, tmp_path)
    old, files = write_retired_leftovers(store, sha)
    pages = ("/guide", "/", "/gate0", "/archetypes", ALL_TAB, BLUES_TAB)
    assert [_get(base + page)[0] for page in pages] == [200] * len(pages)
    # 없어진 화면은 옛 시행 파일이 남아 있어도 없는 주소다
    got = [
        _get(f"{base}/recommend?archetype={BLUES}")[0],
        _get(base + "/blind?method=baseline")[0],
        _get(base + "/blind-audio?method=baseline&trial=0&option=0")[0],
        _post(base + "/blind", {"method": "baseline", "trial": 2, "choice": 0})[0],
    ]
    assert got == [404] * 4
    assert store.read_state("listening") == old
    # 옛 기록이 든 파일에도 재생·결정 기록이 덧붙는다
    pid = by_name(entries)["cal-near"].profile_id
    assert _get(f"{base}/audio/{pid}")[0] == 200
    assert _post(base + "/gate0/decide", {"profile_id": pid, "decision": "pass"})[0] == 303
    assert _post(base + "/golden", {"archetype": BLUES, "profile_id": _ids(store)[0]})[0] == 303
    assert store.read_state("listening") == [
        *old,
        {
            "kind": "play",
            "profile_id": pid,
            "ir_sha256": sha,
            "di_sha256": render.di_clip(store)[1],
        },
        {"kind": "gate0_decision", "profile_id": pid, "decision": "pass", "ir_sha256": sha},
    ]
    assert {path: path.read_bytes() for path in files} == files


PEAK_NOTE = r"([0-9.]+) dB 낮춰 재생"


def _sparse(model, x):
    """실제 run과 같은 계약(같은 길이 float32). 띄엄띄엄한 펄스라 TARGET_LUFS 맞춤에서 넘친다."""
    y = np.zeros_like(x)
    y[::24000] = 0.5
    return y


def test_rows_say_how_much_an_already_rendered_sound_was_turned_down(app, monkeypatch):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    paths = {p.profile_id: p.path for p in pipeline.list_profiles(store)}
    review, usable = _review_ids(store), _ids(store)
    monkeypatch.setattr(runner, "run", _sparse)
    turned_down = {
        pid: render.render(paths[pid], 1.0, store, profile_id=pid).peak_reduction_db
        for pid in (review[0], usable[0])
    }
    monkeypatch.setattr(runner, "run", lambda model, x: x)  # DI 그대로 — 피크가 넘치지 않는다
    for pid in (review[1], usable[1]):  # 깎이지 않은 렌더에는 표시가 없다
        assert render.render(paths[pid], 1.0, store, profile_id=pid).peak_reduction_db == 0.0
    renders = sorted((store.root / render.RENDER_DIR).iterdir())
    for url, shown in (("/gate0", review), ("/archetypes?all=1", usable)):
        rows = _rows(_get(base + url)[2].decode())
        assert sorted(pid for pid, *_ in rows) == sorted(shown)
        notes = {pid: m[1] for pid, _, _, meta, _ in rows if (m := re.search(PEAK_NOTE, meta[-1]))}
        assert notes == {pid: f"{db:.1f}" for pid, db in turned_down.items() if pid in shown}
    # 페이지는 렌더하지 않고 재생 기록도 남기지 않는다
    assert sorted((store.root / render.RENDER_DIR).iterdir()) == renders
    assert store.read_state("listening") is None


def test_reference_players_say_how_much_their_render_was_turned_down(app, monkeypatch):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    paths = _write_refs(store)
    monkeypatch.setattr(runner, "run", _sparse)
    db = render.render(
        paths["amp", "a_plexi.nam"], 1.0, store, extra_ir=paths["cab_ir", "a_cab.wav"]
    ).peak_reduction_db
    players = re.findall(
        r'<div class="ref-row"><div class="who">(.*?)</div><button type="button" class="play" '
        r'data-src="([^"]*)"',
        _get(base + "/gate0")[2].decode(),
    )
    assert len(players) == 5  # 앰프 전용 2개 × (그대로, 합성) + 풀 리그 1개
    notes = {
        html_lib.unescape(src): m[1] for who, src in players if (m := re.search(PEAK_NOTE, who))
    }
    clip = render.default_di_name(store)
    assert notes == {f"/gate0-ref-audio?kind=amp&index=0&cab=1&di={clip}": f"{db:.1f}"}


def test_the_peak_mark_follows_the_chosen_clip(app, monkeypatch):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    pid = _ids(store)[0]
    path = {p.profile_id: p.path for p in pipeline.list_profiles(store)}[pid]
    monkeypatch.setattr(runner, "run", _sparse)
    db = render.render(path, 1.0, store, profile_id=pid, clip="riff").peak_reduction_db
    marks = [
        re.findall(PEAK_NOTE, _get(f"{base}/archetypes?all=1{q}")[2].decode())
        for q in ("&di=riff", "")
    ]
    assert marks == [[f"{db:.1f}"], []]  # 기본 클립 페이지에는 그 클립의 렌더가 없다


def _playable(store):
    """화면에 재생기가 있는 라이브러리 캡처: 포함된 것 중 캐비넷 확인 pass·확인 필요."""
    profiles = pipeline.list_profiles(store)
    judg = pipeline.gate0_judgments(store, profiles)
    keep = ("pass", "needs_review")
    return [p for p in profiles if p.profile_id in judg and judg[p.profile_id].verdict in keep]


def test_prerender_makes_every_player_sound_for_every_clip_once(app, monkeypatch):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    _write_clip(store, "riff")
    paths = _write_refs(store)
    monkeypatch.setattr(runner, "run", _sparse)  # 피크가 넘쳐 '낮춰 재생'이 붙는 소리
    log = []
    playable = _playable(store)
    n_refs = 2 * len(REF_META["amp"]) + len(REF_META["amp_cab"])  # 앰프 전용은 합성도 있다
    clips = list(render.di_clips(store))
    assert web.prerender(store, log.append) == (len(playable) + n_refs) * len(clips)
    for clip in clips:
        di_sha, ir_sha = render.render_inputs(store, clip)
        assert [True] * len(playable) == [
            render.cached(store, p.profile_id, 1.0, di_sha, ir_sha) is not None for p in playable
        ]
        amp = read_nam(paths["amp", "a_plexi.nam"], paths["amp", "a_plexi.nam"].parent)
        cab = _sha(paths["cab_ir", "a_cab.wav"])
        assert render.cached(store, amp.profile_id, 1.0, di_sha, ir_sha, cab) is not None
    # 이미 있는 소리는 다시 만들지 않고, 재생 기록을 남기지 않는다
    assert (web.prerender(store, log.append), store.read_state("listening")) == (0, None)
    assert log[-1] == "소리 미리 만들기: 새로 0개, 실패 0개"
    # 미리 만든 뒤에는 한 번도 재생하지 않은 캡처에도 '낮춰 재생'이 붙는다
    html = _get(base + "/gate0")[2].decode()
    assert len(re.findall(PEAK_NOTE, html)) == len(_review_ids(store)) + n_refs


def test_prerender_skips_a_broken_clip_and_keeps_going(app, monkeypatch):
    store, _, _, tmp_path = app
    _configure_audio(store, tmp_path)
    (store.root / "di").mkdir()
    (store.root / "di" / "junk.wav").write_bytes(b"not audio")
    monkeypatch.setattr(runner, "run", lambda model, x: x)
    log = []
    n = len(_playable(store))
    assert web.prerender(store, log.append) == n  # 기본 클립은 다 만든다
    assert log[-1] == f"소리 미리 만들기: 새로 {n}개, 실패 {n}개"
    assert len([line for line in log if "junk.wav" in line]) == 1  # 같은 사유는 한 줄로 모은다


def test_prerender_without_a_reference_ir_does_nothing(app):
    store, *_ = app
    log = []
    assert (web.prerender(store, log.append), log) == (0, ["소리 미리 만들기: 기준 IR·클립 없음"])


@pytest.mark.parametrize("change", ["ir-rewritten", "di-deleted"])
def test_pages_stay_up_and_say_why_when_a_set_file_changed(app, change):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    if change == "ir-rewritten":
        sf.write(tmp_path / "ir.wav", np.r_[0.5, np.zeros(99)].astype(np.float32), 48000)
        why = "sha256 불일치"
    else:
        (tmp_path / "di.wav").unlink()
        why = "di.wav"
    for url in ("/gate0", "/archetypes?all=1"):
        status, _, body = _get(base + url)
        notice = r'<p class="notice bad">지금은 재생할 수 없습니다: ([^<]*)</p>'
        (warn,) = re.findall(notice, body.decode())
        assert (status, why in html_lib.unescape(warn)) == (200, True)


# ---- 화면 용어(2026-12-05 사용자 결정: 일반어로, 음악 용어는 마우스를 올리면 설명) ----

RETIRED = [  # 화면에서 뺀 말. 저장 값·명령·주소에는 남는다
    "서열",
    "Gate 0",
    "서명",
    "소리 특징",  # 2026-12-10: 서명 → 아키타입 특징, 측정값 → Metric
    "핵심",
    "약함",
    "Q_tech",
    "백분위",
    "기술값",
    "켑스트럼",
    "앵커",
    "저왜율",
    "감쇠",
    "(pass)",
    "(cab)",
    "state",
    "새로고침",  # 화면이 어떻게 만들어지는지는 사용자가 알 일이 아니다
    "낡았",
    "sha256",
    "calibrate",
    "evaluate",
    "gear_type",
    "profile_id",
]


def _shown_text(html):
    """사람에게 보이는 글자: 스타일·스크립트를 뺀 본문과, 마우스를 올리면 나오는 title."""
    body = re.sub(r"<(style|script)>.*?</\1>", "", html, flags=re.S)
    return " ".join([re.sub(r"<[^>]+>", " ", body), *re.findall(r'title="([^"]*)"', body)])


def test_every_screen_speaks_plain_words(app):
    store, _, base, tmp_path = app
    _configure_audio(store, tmp_path)
    ids = _ids(store)
    tiers = ["핵심"] * 5 + ["계열"] * 3 + ["약함"] * 3
    tags = {p: {"label": p[:4], "tags": [_tag(BLUES, t)]} for p, t in zip(ids, tiers, strict=False)}
    store.write_state("tags", tags)
    set_qtech_raw(store, ids[0], tail_dropout_ratio=qtech.FAIL_LINE["tail_dropout_ratio"])
    pages = ["/", "/gate0", BLUES_TAB, ALL_TAB, "/guide"]
    html = {url: _get(base + url)[2].decode() for url in pages}
    # 각 화면에 실제로 보일 것이 있어야 이 검사가 뜻이 있다: 확인 필요 버튼, 순위 표, 결함 행
    assert [
        '<button name="decision" value="pass">' in html["/gate0"],
        '<table class="rank">' in html[BLUES_TAB],
        f"결함: {DEFECT_SHOWN['tail_dropout_ratio']}" in html[BLUES_TAB],
    ] == [True, True, True]
    found = {url: [w for w in RETIRED if w in _shown_text(h)] for url, h in html.items()}
    assert found == {url: [] for url in pages}


def test_every_descriptor_has_a_plain_name_and_a_listening_tip():
    assert list(web.DESCRIPTOR_INFO) == list(ranking.DESCRIPTORS)
    names = [name for name, _ in web.DESCRIPTOR_INFO.values()]
    assert len(set(names)) == len(names)  # 고르는 칸에서 이름으로 가를 수 있다
    # 설명은 세 문장 이내: 값이 크고 작을 때 어떻게 들리는지, 클립에서 무엇을 들을지
    assert [
        (
            tip.count(". ") + 1 in (1, 2, 3),
            re.search(r"(높|낮|크|작|짧|길)(으면|을수록|면)", tip) is not None,
            tip.endswith("들어 보세요."),
        )
        for _, tip in web.DESCRIPTOR_INFO.values()
    ] == [(True, True, True)] * len(names)


def test_defect_names_cover_every_metric_that_can_flag_a_capture():
    assert {m: web._defect_note((m,)) for m in qtech.FAIL_LINE} == {
        m: f"결함: {name}" for m, name in DEFECT_SHOWN.items()
    }
