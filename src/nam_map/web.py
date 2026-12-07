"""로컬 HTML 화면. 표준 라이브러리 `http.server`, 127.0.0.1에만 바인드한다.

페이지: 안내(/guide — 전체 흐름·용어), 순위표(/), Gate 0 확인(/gate0), 추천·골든(/archetypes).
모든 재생은 `render.render`를 거치고
청취 기록에 기준 IR·DI sha256이 남는다. 기준 IR·DI가 없으면 재생은 409 에러다.
듣는 DI 클립은 페이지마다 고르고(`?di=<이름>`), 그 페이지의 모든 재생에 같은 클립을 쓴다.

/gate0의 '기준 예시'는 `<store.root>/gate0_reference/`에서 읽는다: `amp/*.nam`(앰프 전용 캡처),
`amp_cab/*.nam`(풀 리그 캡처 — Amp + Cab), `cab_ir/*.wav`(선택 — 이름순 첫 파일로 앰프 전용
캡처에 캐비넷 IR을 한 번 더 건 소리를 합성한다). 두 폴더에서 이름이 같은 파일은 같은 앰프로
보고 한 카드에 묶는다. 라이브러리 밖 폴더라 점수·순위·추천·확인 필요 목록에 들지 않는다.

/archetypes가 추천 화면이다. 추천 = 요구사항(아키타입)에 가까운 순서(`ranking.rank`: 의미 등급 →
소리 점수). 탭 하나에 아키타입 하나(`?archetype=이름`, 고르지 않으면 첫 아키타입), 한 프로파일이
여러 탭에 있어도 된다. 전체 목록은 `?all=1` 탭이다. 골든은 서열에서 귀로 확인한 캡처의 표시일 뿐
계산에 쓰지 않고, 목록에서 빠지지 않는다. 결함 검사에 걸린 후보는 순위 없이 끝에 나오고 걸린
지표만 보이며 지정 버튼이 없다. 태그(state `tags.json`)가 없으면 탭 없이 전체 목록만 보인다.
"""

import hashlib
import html
import math
import time
import traceback
import unicodedata
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, quote, urlsplit

import numpy as np

from nam_map import archetypes, listening, pipeline, ranking, render
from nam_map.nam_file import read_nam
from nam_map.store import Store

HOST = "127.0.0.1"
PORT = 8766  # anagram-tone-maker의 `cli.py studio` 기본 포트(8765)와 겹치지 않게
MAX_FORM_BYTES = 64 * 1024  # 이 화면의 폼은 ID·이름 몇 개뿐이다
NAV = (
    ("/guide", "안내"),
    ("/", "프로파일"),
    ("/gate0", "캐비넷 확인"),
    ("/archetypes", "추천·골든"),
)
REF_DIR = "gate0_reference"
# 하위 폴더 → 재생기 이름
REF_LABELS = {"amp": "앰프 전용 캡처", "amp_cab": "풀 리그 캡처(Amp + Cab)"}
REF_CAB = "앰프 전용 캡처 + 캐비넷 IR(합성)"
LISTEN_MV = 1.0  # 화면의 재생과 피크 표시가 같은 서브모델을 본다
PRERENDER_IDLE = "소리 미리 만들기: 새로 0개, 실패 0개"
IR_NOTE = (
    '<p class="note">이 화면의 모든 재생은 기준 캐비넷 IR을 한 번 거친 소리다.</p>'
    '<p class="note">‘작게 들림’은 한 번 재생한 소리에만 붙는다(새로고침하면 보인다).</p>'
)
REF_NOTES = (
    '<p class="note">앰프 전용 캡처는 보통의 앰프 소리다. 풀 리그 캡처와 합성은 캐비넷이 두 번 '
    "걸려 먹먹하다 — 이 먹먹함이 판단 단서다.</p>"
)
REVIEW_HELP = (
    "<h2>확인 필요</h2>"
    "<p>엔진이 캐비넷 포함 여부를 정하지 못한 캡처다. 듣고 누르면 바로 저장된다.</p>"
    "<dl><dt>앰프 전용</dt><dd>캐비넷 없음. 점수·추천 대상에 넣는다.</dd>"
    "<dt>캐비넷 포함</dt><dd>캐비넷 있음. 대상에서 뺀다.</dd></dl>"
    '<p class="note">고역이 가파르게 떨어질수록(고역 기울기가 더 큰 음수), '
    "캐비넷 울림 흔적이 클수록 캐비넷일 가능성이 크다.</p>"
)
# 안내(/guide)의 흐름: (이름, 누가, 무엇을 하는지, 왜 하는지, 그 단계의 화면). 명령어는 싣지 않는다.
# 수치는 엔진 상수에서 가져온다
GUIDE_STEPS = (
    (
        "준비",
        "사람",
        "들을 때 쓸 캐비넷 하나와 기타 연주 녹음을 정한다.",
        "모든 캡처를 같은 조건으로 들어야 소리 차이가 캡처에서만 나온다.",
        None,
    ),
    (
        "측정",
        "엔진",
        "엔진이 캡처마다 시험 신호를 넣어 소리를 숫자로 잰다. "
        "페달처럼 앰프가 아닌 것은 여기서 빠진다.",
        "수백 개를 다 들어 볼 수는 없어서, 먼저 숫자로 비교할 수 있게 한다.",
        "/",
    ),
    (
        "기준 잡기",
        "엔진",
        "엔진이 라이브러리 전체를 보고 두 가지 기준을 정한다: "
        "캐비넷이 섞였다고 볼 경계, 그리고 보통 품질.",
        "판정과 점수는 이 기준에 견줘 매긴다. "
        "보통 품질은 캡처가 늘거나 캐비넷 확인이 끝나면 다시 잰다.",
        None,
    ),
    (
        "캐비넷 확인",
        "사람",
        "엔진이 캐비넷이 들었는지 가르지 못한 캡처를 직접 듣고 정한다.",
        "캐비넷이 이미 든 캡처를 쓰면 캐비넷이 두 번 걸려 먹먹해지므로, 추천에서 빼야 한다.",
        "/gate0",
    ),
    (
        "결함 검사",
        "엔진",
        "심하게 망가진 캡처를 측정값으로 걸러 낸다.",
        "일부러 심어 본 가장 강한 결함만큼 나쁜 캡처는 추천에서 뺀다. 귀로 들을 필요가 없다.",
        None,
    ),
    (
        "태그",
        "에이전트",
        "캡처 이름과 회로 계보를 읽어, 어느 아키타입에 얼마나 가까운지 등급을 단다.",
        "엔진은 숫자만 재고 어떤 앰프인지는 모른다. 한 캡처가 여러 아키타입에 들 수 있다.",
        None,
    ),
    (
        "추천",
        "엔진",
        "아키타입마다 캡처를 등급이 먼저, 그다음 소리 점수 순으로 세운다.",
        "요구사항에 가장 가까운 캡처가 위에 온다. "
        "소리 점수는 그 아키타입의 특징을 측정값으로 잰 것이다.",
        "/archetypes",
    ),
    (
        "골든 표시",
        "사람",
        "추천 위쪽을 듣고 마음에 드는 캡처에 표시한다.",
        "즐겨찾기다. 추천 계산에는 쓰지 않는다. "
        "표시한 캡처가 위쪽에 있는지로 순서가 귀와 맞는지 본다.",
        "/archetypes",
    ),
)
GUIDE_TERMS = (
    ("프로파일", "장비(앰프·페달 등) 소리를 본뜬 파일 하나. 캡처라고도 한다."),
    (REF_LABELS["amp"], "캐비넷 없이 앰프만 본뜬 것. 점수·추천은 이것만 쓴다."),
    (REF_LABELS["amp_cab"], "캐비넷까지 함께 본뜬 것. 캐비넷 확인에서 걸러 낸다."),
    ("기준 IR", "듣는 화면의 모든 재생에 한 번 거는 캐비넷 하나."),
    ("DI 클립", "재생에 쓰는 기타 연주 녹음. 화면마다 고를 수 있다."),
    ("캐비넷 확인", "캡처에 캐비넷이 들었는지 가르는 판정."),
    (
        "기술 품질",
        "캡처의 기술 결함을 잰 값. 심하게 나쁜 캡처는 추천에서 빠진다. "
        "0~100 점수는 참고로만 보여 준다.",
    ),
    ("아키타입", "목표로 삼는 톤의 이름표(예: 80년대 하드록 크런치)."),
    ("등급", "캡처가 아키타입의 기준 앰프와 얼마나 가까운지: 기준 앰프 > 같은 계열 > 일부만 맞음."),
    (
        "소리 특징",
        "아키타입다운 소리를 측정값으로 적은 항목. "
        "표 머리에 마우스를 올리면 들어 보는 법이 나온다.",
    ),
    ("골든", "추천에서 듣고 고른 캡처의 표시(즐겨찾기). 추천 계산에는 쓰지 않는다."),
)
# 화면 용어(2026-12-05 사용자 결정): 저장 값·명령·주소는 그대로 두고 보이는 이름만 바꾼다
_TIER_NAMES = {"핵심": "기준 앰프", "계열": "같은 계열", "약함": "일부만 맞음"}
_STATUS_NAMES = {  # 프로파일 표의 상태(포함 여부·캐비넷 판정)
    "included": "포함",
    "excluded": "제외",
    "failed": "실패",
    "pass": "앰프 전용",
    "needs_review": "확인 필요",
    "cab": "캐비넷 포함",
}
_DEFECT_NAMES = {  # 결함 검사 선(qtech.FAIL_LINE)이 있는 지표만 걸린다
    "asr_db": "앨리어싱(거친 고음 잡음)",
    "ring_peak_db": "링잉(초고역에서 삐 하는 소리)",
    "tail_dropout_ratio": "꼬리 끊김(소리 끝이 뚝 끊김)",
}
_EVEN_ODD = (
    "배음 중 짝수 쪽이 많은지 홀수 쪽이 많은지. 높으면 둥글고 따뜻하며, 낮으면 거칠고 날이 선다. "
    "길게 울리는 음의 소리 결을 들어 본다."
)
# 측정값 → (이름, 마우스를 올리면 나오는 설명: 높고 낮음이 어떻게 들리는지와 클립에서 무엇을 들을지)
DESCRIPTOR_INFO = {
    "thd-30": (
        "아주 약하게 칠 때 왜곡",
        "아주 살살 쳤을 때 소리가 지글거리는 정도. 높으면 살살 쳐도 크런치가 남고, "
        "낮으면 깨끗하다. 가장 여리게 친 음이 깨끗한지 들어 본다.",
    ),
    "thd-20": (
        "약하게 칠 때 왜곡",
        "가볍게 쳤을 때 소리가 지글거리는 정도. 높을수록 일그러진다. "
        "가볍게 친 음이 지글거리는지 들어 본다.",
    ),
    "even_odd-20": ("짝수·홀수 배음(약하게)", _EVEN_ODD),
    "thd-10": (
        "세게 칠 때 왜곡",
        "힘주어 쳤을 때 소리가 지글거리는 정도. 높을수록 일그러진다. "
        "세게 친 코드가 일그러지는지 들어 본다.",
    ),
    "even_odd-10": ("짝수·홀수 배음(세게)", _EVEN_ODD),
    "thd-3": (
        "아주 세게 칠 때 왜곡",
        "있는 힘껏 쳤을 때 소리가 지글거리는 정도. 높을수록 일그러진다. "
        "가장 세게 친 음이 얼마나 깨지는지 들어 본다.",
    ),
    "thd_max": (
        "가장 센 왜곡",
        "살살부터 세게까지 칠 때 가장 많이 일그러진 정도. 낮을수록 세게 쳐도 깨끗하다. "
        "세게 친 코드가 깨지는지 들어 본다.",
    ),
    "drive_slope": (
        "세기에 따른 왜곡 변화",
        "살살 칠 때와 세게 칠 때의 왜곡 차이. 크면 피킹 세기로 클린과 크런치를 오가고, "
        "작으면 세기와 상관없이 소리가 비슷하다. 약하게 친 곳과 세게 친 곳의 차이를 들어 본다.",
    ),
    "even_odd_avg": ("짝수·홀수 배음(평균)", _EVEN_ODD),
    "palm_low": (
        "팜뮤트 저음 길이",
        "팜뮤트로 저음 줄을 쳤을 때 저음이 남는 시간. 짧으면 리프가 또렷하게 끊기고, "
        "길면 묵직하게 울린다. 빠른 팜뮤트 리프에서 음이 뭉개지는지 들어 본다.",
    ),
    "low": (
        "저음 60~150 Hz",
        "저음 줄의 무게감. 높으면 두툼하지만 지나치면 웅웅거리고, 낮으면 단단하고 가볍다. "
        "낮은 음이 웅웅거리는지 가벼운지 들어 본다.",
    ),
    "lowmid": (
        "저중음 300~630 Hz",
        "소리의 몸통이 생기는 대역. 낮으면(딥) 맑고 트이고, 높으면 두껍지만 먹먹해진다. "
        "코드가 탁하게 뭉치는지 들어 본다.",
    ),
    "mid750": (
        "중음 620~1000 Hz",
        "소리가 앞으로 나오는 대역. 높으면 노래하듯 또렷하고, 낮으면(스쿱) 가운데가 파인 "
        "메탈 소리가 된다. 리드 단음이 앞으로 나오는지 들어 본다.",
    ),
    "upmid": (
        "고중음 1.5~3.4 kHz",
        "피킹 순간의 또렷함(어택)이 나오는 대역. 높으면 음이 하나하나 튀어나오지만 지나치면 "
        "귀가 따갑고, 낮으면 부드럽다. 빠른 단음이 하나하나 들리는지 들어 본다.",
    ),
    "bite": (
        "바이트 2.5~4.3 kHz",
        "코드에 붙는 까칠하게 무는 느낌. 높으면 공격적으로 뚫고 나오고, 낮으면 순하다. "
        "코드를 친 순간 까칠하게 무는지 들어 본다.",
    ),
    "air": (
        "초고역 6~11.5 kHz",
        "반짝임과 공기감. 높으면 밝지만 쉭쉭거림도 커지고, 낮으면 차분하고 따뜻하다. "
        "클린 코드의 반짝임이나 디스토션의 치찰음을 들어 본다.",
    ),
}
# 속성 선택자 값에는 따옴표를 쓰지 않는다 — 이 글자들도 페이지 HTML의 일부다
_STYLE = (
    ":root{color-scheme:light dark;--bg:#f7f7f8;--fg:#1d1f23;--muted:#5c6470;--line:#d3d7dd;"
    "--card:#fff;--alt:#eceef2;--accent:#1a5fb4;--on-accent:#fff;"
    "--t1:#1a5fb4;--t2:#26a269;--t3:#9141ac;--warn:#c64600}"
    "@media (prefers-color-scheme:dark){:root{--bg:#17191c;--fg:#e4e6ea;--muted:#a3abb6;"
    "--line:#3b4047;--card:#1f2226;--alt:#282c32;--accent:#8ab4f8;--on-accent:#111;"
    "--t1:#8ab4f8;--t2:#57e389;--t3:#dc8add;--warn:#ffa348}}"
    "body{font-family:system-ui,-apple-system,'Segoe UI','Noto Sans KR','Malgun Gothic',"
    "sans-serif;line-height:1.6;max-width:960px;margin:0 auto;padding:16px 20px 48px;"
    "background:var(--bg);color:var(--fg)}"
    "nav{display:flex;flex-wrap:wrap;gap:4px 18px;padding-bottom:10px;"
    "border-bottom:1px solid var(--line)}"
    "a{color:var(--accent)}h1{font-size:1.5rem;margin:20px 0 12px}"
    "h2{font-size:1.1rem;margin:28px 0 8px}p{margin:10px 0}form{margin:0}"
    "table{display:block;overflow-x:auto;border-collapse:collapse;font-size:.92rem}"
    "th,td{padding:8px 12px;text-align:left;vertical-align:top;"
    "border-bottom:1px solid var(--line)}"
    "th{background:var(--alt);white-space:nowrap;border-bottom-width:2px}"
    "tr:nth-child(odd) td{background:var(--alt)}"
    ".rows{list-style:none;padding:0;margin:12px 0}"
    ".rows>li{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;padding:10px 14px;"
    "margin:8px 0;border:1px solid var(--line);border-radius:6px;background:var(--card)}"
    ".rows form{display:flex;flex-wrap:wrap;align-items:center;gap:8px}"
    # 긴 캡처 이름(밑줄로 이은 한 낱말)은 줄을 넘길 때만 쪼갠다 — 폭이 되면 낱말을 지킨다
    ".desc{flex:1 1 240px;max-width:100%;overflow-wrap:break-word}"
    ".gear{color:var(--muted)}td .gear{display:block}"
    ".play{display:flex;flex-direction:column;font-size:.9rem}"
    "audio{width:280px;max-width:100%;height:36px;vertical-align:middle}"
    "button,select{font:inherit;color:inherit}"
    "button{padding:6px 14px;border:1px solid var(--line);border-radius:6px;"
    "background:var(--alt);cursor:pointer}"
    "button:hover{border-color:var(--accent)}"
    "button[value=pass]{background:var(--accent);border-color:var(--accent);"
    "color:var(--on-accent)}"
    "button[value=cab]{background:transparent;border:2px dashed var(--accent);"
    "color:var(--accent)}"
    "select{padding:5px 8px;border:1px solid var(--line);border-radius:6px;"
    "background:var(--card)}"
    ":focus-visible{outline:2px solid var(--accent);outline-offset:2px}"
    ".note{color:var(--muted);font-size:.92rem}"
    ".tabs{display:flex;flex-wrap:wrap;gap:4px 14px}"
    # 기준 예시: 앰프마다 카드 하나, 카드 안의 두 칸은 subgrid로 옆 카드와 줄을 맞춘다
    ".refs{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;"
    "margin:14px 0}"
    ".ref{display:grid;grid-row:span 3;grid-template-rows:subgrid;gap:10px;min-width:0;"
    "padding:12px 14px;border:1px solid var(--line);border-radius:6px;background:var(--card)}"
    ".ref h3{font-size:1rem;margin:0}"
    ".cap{display:flex;flex-direction:column;gap:6px;min-width:0;padding-top:10px;"
    "border-top:1px solid var(--line)}"
    ".cap audio{width:100%}.none{color:var(--muted)}"
    "dl{display:grid;grid-template-columns:max-content 1fr;gap:6px 14px;margin:10px 0}"
    "dt{font-weight:600}dd{margin:0}"
    ".steps{padding-left:1.5em}.steps li{margin:14px 0}.status{color:var(--accent)}"
    ".why{color:var(--muted)}"
    # 서열 표: 전역 줄무늬·줄바꿈 금지를 이 표에서만 푼다(칸 색은 인라인 style)
    ".rank th{white-space:normal;vertical-align:bottom;font-weight:400;background:none}"
    # 띠 머리 줄은 위에 맞춘다 — 띠 아래 글이 두 줄이어도 등급 이름이 띠 줄과 같은 높이에 온다
    ".rank thead tr:first-child th{vertical-align:top}"
    ".rank tr[data-pid] td:first-child{min-width:14em}"
    ".rank th,.rank td{padding:4px 6px}.rank tr td{background:none}"
    ".rank td.c{text-align:center;font-variant-numeric:tabular-nums}"
    ".rank tr.g td{color:var(--muted);font-size:.85rem;padding-top:10px}"
    ".rank tr[data-pid]{cursor:pointer}.rank tr.on td{font-weight:600}"
    # 줄 이름 칸은 가장 긴 이름('어느 아키타입에도 없음 N')이 잘리지 않을 너비
    ".rank button{padding:0 6px;min-width:2.4em}.rank svg.lanes{min-width:130px}"
    ".rank svg.strip{overflow:visible}"
    ".rank button[aria-pressed=true]{background:var(--fg);border-color:var(--fg);color:var(--bg)}"
    ".rank svg text{fill:var(--muted);font-size:10px}"
    ".rank svg text.pn{fill:var(--bg);font-size:8px;font-weight:700}"
    ".lane{fill:var(--alt)}.d0,.d4{fill:var(--muted);opacity:.4}.d1{fill:var(--t1);opacity:.85}"
    ".d2{fill:var(--t2);opacity:.85}.d3{fill:var(--t3);opacity:.85}"
    "circle.out{fill:none;stroke:var(--fg);stroke-width:.7;opacity:.8}"  # 1~99% 밖, 가장자리
    "g.pin{display:none}g.pin.on{display:inline}.pin rect,.pin circle{fill:var(--fg)}"
    ".pin rect{opacity:.5}"
    ".lead{font-size:.8rem;color:var(--muted)}.lead b{color:var(--fg)}"
    ".lead b.warn{color:var(--warn)}"
    # 프로파일 탭의 리지라인
    ".tip{cursor:help;text-decoration:underline dotted}"  # 마우스를 올리면 설명이 나오는 말
    ".ridges{display:block;margin:8px 0;overflow:visible}"  # 끝 눈금 글자가 잘리지 않게
    ".ridges text{fill:var(--muted);font-size:11px}"
    ".ridges .grid{fill:var(--line)}.ridge-area{fill:var(--accent);fill-opacity:.3;"
    "stroke:var(--accent);stroke-width:1}.tick{fill:var(--accent);opacity:.8}"
    ".ridge-all .ridge-area{fill:var(--muted);stroke:var(--muted)}"
    ".ridge-all .tick{fill:var(--muted)}"
)


class HttpError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


def _e(x: object) -> str:
    return html.escape(str(x))


def _page(title: str, body: str, clip: str | None = None) -> bytes:
    nav = "".join(f'<a href="{_e(_with_di(u, clip))}">{_e(name)}</a>' for u, name in NAV)
    return (
        f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>{_e(title)}</title>'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<style>{_STYLE}</style></head>"
        f"<body><nav>{nav}</nav><h1>{_e(title)}</h1>{body}</body></html>"
    ).encode()


def _gear(meta: dict) -> str:
    """`.nam` metadata의 장비 표시(HTML). 보여 줄 값이 없으면 빈 문자열."""

    def text(key: str) -> str:
        v = meta.get(key)
        return "" if v is None or str(v) == "T3K-Null" else str(v)

    make, model = text("gear_make"), text("gear_model")
    gain = meta.get("gain")
    parts = [
        make if make == model else f"{make} {model}".strip(),
        text("tone_type"),
        f"gain {gain:.2f}" if isinstance(gain, int | float) and not isinstance(gain, bool) else "",
    ]
    label = " · ".join(part for part in parts if part)
    return f' <small class="gear">{_e(label)}</small>' if label else ""


def _defect_note(metrics: tuple[str, ...]) -> str:
    """결함 검사에 걸린 지표 표시. 걸린 것이 없으면 빈 문자열."""
    return f"결함: {', '.join(_DEFECT_NAMES[m] for m in metrics)}" if metrics else ""


def _qtech_stale_note(store: Store, profiles) -> str:
    """Q_tech 값을 보이는 화면의 한 줄: 조정 뒤 캡처 구성이 바뀌었으면 알린다."""
    stale = pipeline.qtech_stale(store, profiles)
    return f'<p class="note">{_e(pipeline.QTECH_STALE)}</p>' if stale else ""


def _unmeasured_note(profiles) -> str:
    """측정 안 된 캡처는 점수·순위·확인 목록에서 조용히 빠진다 — 그 원인을 먼저 한 줄로 알린다."""
    n = sum(not p.measured for p in pipeline.included(profiles))
    text = f"측정 안 된 캡처 {n}개 — 다시 측정할 때까지 순위·점수에서 빠진다."
    return f'<p class="note">{text}</p>' if n else ""


def _audio(src: str) -> str:
    return f'<audio controls preload="none" src="{_e(src)}"></audio>'


def _render_inputs(store: Store, clip: str | None) -> tuple[tuple[str, str] | None, str]:
    """(피크 표시용 렌더 입력, 경고 HTML). 설정 뒤 IR·DI 파일이 바뀌거나 없어졌으면 표시를 끄고
    사유를 보인다 — 서열·골든 화면은 소리 없이도 쓸 수 있고, 재생은 같은 사유로 409를 낸다."""
    try:
        return render.render_inputs(store, clip), ""
    except (ValueError, OSError) as e:
        return None, f'<p class="note">피크 표시 꺼짐: {_e(str(e))}</p>'


def _peak(store: Store, inputs: tuple[str, str] | None, pid: str, extra: str | None = None) -> str:
    """이미 렌더한 소리가 피크 때문에 작아졌으면 그 양(HTML). 렌더하지 않는다."""
    rec = None if inputs is None else render.cached(store, pid, LISTEN_MV, *inputs, extra)
    if rec is None or round(rec.peak_reduction_db, 1) == 0:
        return ""
    return f' <small class="why">피크 때문에 {rec.peak_reduction_db:.1f} dB 작게 들림</small>'


def _refs(store: Store) -> tuple[dict[str, list[Path]], Path | None]:
    """Gate 0 기준 예시: (종류 → 이름순 `.nam`, 합성용 캐비넷 IR — 이름순 첫 파일, 없으면 None)."""
    base = store.root / REF_DIR
    files = {k: sorted(p for p in (base / k).glob("*.nam") if p.is_file()) for k in REF_LABELS}
    irs = sorted(p for p in (base / "cab_ir").glob("*.wav") if p.is_file())
    return files, irs[0] if irs else None


def prerender(store: Store, log: Callable[[str], None] = print) -> int:
    """화면의 모든 재생기 소리를 클립마다 미리 만든다(이미 있으면 건너뛴다). 새로 만든 수를 낸다.

    재생기가 있는 것: 캐비넷 확인이 pass·확인 필요인 라이브러리 캡처와 기준 예시(합성 포함).
    재생 주소와 같은 `render.render`를 부르므로 캐시 키가 같고, 재생 기록은 남기지 않는다.
    한 소리가 실패해도 계속하고, 같은 사유는 한 줄로 모아 끝에 적는다.
    """
    try:
        clips = list(render.di_clips(store))
        if not clips or render.render_inputs(store, clips[0]) is None:
            log("소리 미리 만들기: 기준 IR·클립 없음")
            return 0
        profiles = pipeline.list_profiles(store)
        judg = pipeline.gate0_judgments(store, profiles)
    except (ValueError, OSError) as e:  # 설정 파일이 바뀜·Gate 0 조정 없음: 다음 번에 다시 본다
        log(f"소리 미리 만들기: 시작 못 함 — {e}")
        return 0
    playable = [
        p
        for p in profiles
        if p.profile_id in judg and judg[p.profile_id].verdict in ("pass", "needs_review")
    ]
    jobs: list[tuple[Path, str, Path | None]] = [(p.path, p.profile_id, None) for p in playable]
    made, failed = 0, Counter[str]()
    refs, cab_ir = _refs(store)
    cab_sha = None if cab_ir is None else hashlib.sha256(cab_ir.read_bytes()).hexdigest()
    for kind, paths in refs.items():
        for path in paths:
            try:
                pid = read_nam(path, path.parent).profile_id
            except (ValueError, OSError) as e:  # 읽지 못한 예시는 화면도 '예시 없음'이다
                failed[str(e)] += 1
                continue
            jobs.append((path, pid, None))
            if kind == "amp" and cab_ir is not None:
                jobs.append((path, pid, cab_ir))
    last = time.monotonic()
    for clip in clips:
        try:
            di_sha, ir_sha = cast(tuple[str, str], render.render_inputs(store, clip))
        except (ValueError, OSError) as e:
            failed[f"{clip}: {e}"] += 1
            continue
        for path, pid, extra in jobs:
            extra_sha = None if extra is None else cab_sha
            if render.cached(store, pid, LISTEN_MV, di_sha, ir_sha, extra_sha) is not None:
                continue
            try:
                render.render(path, LISTEN_MV, store, profile_id=pid, clip=clip, extra_ir=extra)
                made += 1
            except Exception as e:  # 한 소리의 실패가 나머지를 막지 않게 사유만 모은다
                failed[str(e)] += 1
            if time.monotonic() - last >= 60:  # 오래 걸리는 첫 실행의 진행 표시
                log(f"소리 미리 만들기: {clip} · 새로 {made}개, 실패 {sum(failed.values())}개")
                last = time.monotonic()
    for reason, n in failed.items():
        log(f"소리 미리 만들기 실패 {n}개: {reason}")
    log(f"소리 미리 만들기: 새로 {made}개, 실패 {sum(failed.values())}개")  # 0·0 = PRERENDER_IDLE
    return made


def _ref_player(label: str, kind: str, index: int, cab: int, clip: str | None, note: str) -> str:
    src = _with_di(f"/gate0-ref-audio?kind={kind}&index={index}&cab={cab}", clip)
    return f'<span class="play">{_e(label)} {_audio(src)}{note}</span>'


def _ref_section(store: Store, clip: str | None, inputs: tuple[str, str] | None) -> str:
    """/gate0의 기준 예시 구역. 들을 캡처(`amp/`·`amp_cab/`의 `.nam`)가 없으면 빈 문자열.

    파일 이름마다 카드 하나를 그린다(같은 이름 = 같은 앰프): 위 칸은 앰프 전용 캡처, 아래 칸은
    풀 리그 캡처.
    """
    files, cab_ir = _refs(store)
    if not any(files.values()):
        return ""
    index = {kind: {p.name: i for i, p in enumerate(paths)} for kind, paths in files.items()}
    cab_sha = None if cab_ir is None else hashlib.sha256(cab_ir.read_bytes()).hexdigest()

    def cap(kind: str, name: str) -> str:
        if name not in index[kind]:
            return '<div class="cap none">예시 없음</div>'
        i = index[kind][name]
        nf = read_nam(files[kind][i], files[kind][i].parent)
        pid = nf.profile_id
        players = _ref_player(REF_LABELS[kind], kind, i, 0, clip, _peak(store, inputs, pid))
        if kind == "amp" and cab_sha is not None:
            note = _peak(store, inputs, pid, cab_sha)
            players += _ref_player(REF_CAB, kind, i, 1, clip, note)
        return f'<div class="cap">{_gear(nf.metadata)}{players}</div>'

    cards = "".join(
        f'<section class="ref"><h3>{_e(Path(name).stem)}</h3>'
        f"{cap('amp', name)}{cap('amp_cab', name)}</section>"
        for name in sorted({p.name for paths in files.values() for p in paths})
    )
    return f'<h2>기준 예시</h2>{REF_NOTES}<div class="refs">{cards}</div>'


def _with_di(url: str, clip: str | None) -> str:
    """URL에 DI 클립을 싣는다 — 브라우저가 다른 클립의 렌더를 캐시에서 재생하지 않게 한다."""
    if clip is None:
        return url
    return f"{url}{'&' if '?' in url else '?'}di={quote(clip, safe='')}"


def _hidden_di(clip: str | None) -> str:
    return "" if clip is None else f'<input type="hidden" name="di" value="{_e(clip)}">'


def _picker(store: Store, clip: str | None, keep: dict[str, str]) -> str:
    """DI 클립 고르기. 한 페이지의 재생은 모두 고른 클립 하나로 한다.

    `keep`은 클립을 바꿔도 지킬 그 페이지의 쿼리 값이다.
    """
    default = render.default_di_name(store)
    unset = '<option value="" selected>(기본 클립 미설정)</option>' if clip is None else ""
    opts = unset + "".join(
        f'<option value="{_e(n)}"{" selected" if n == clip else ""}>'
        f"{_e(n)}{' (기본)' if n == default else ''}</option>"
        for n in render.di_clips(store)
    )
    select = f'<label>DI 클립 <select name="di">{opts}</select></label>'
    hidden = "".join(
        f'<input type="hidden" name="{_e(k)}" value="{_e(v)}">' for k, v in keep.items()
    )
    form = f'<form method="get"><p>{hidden}{select} <button>클립 적용</button></p></form>'
    return IR_NOTE + form


# 서열 표 + 항목마다 띠(2026-12-02 사용자 승인): 줄 이름 → (점 클래스, 줄 위, 줄 아래 px).
# 태그 없음은 다른 아키타입에 있는지로 두 줄(2026-12-05 사용자 결정)
_LANES: dict[str, tuple[int, int, int]] = {
    "기준 앰프": (1, 0, 18),
    "같은 계열": (2, 18, 36),
    "일부만 맞음": (3, 36, 57),
    "다른 아키타입": (0, 57, 87),
    "어느 아키타입에도 없음": (4, 87, 102),
}
_STRIP_W, _STRIP_H = 150, 102
_SHOW = {"핵심": 5, "계열": 3, "약함": 3}  # 표에 보일 등급별 위 몇 개
# 행을 누르면 그 캡처의 번호 표시를 띠마다 켜고 끈다
_PIN_JS = (
    "document.querySelector('table.rank').addEventListener('click',e=>{"
    "const r=e.target.closest('tr[data-pid]');if(!r)return;"
    "const on=!r.classList.contains('on');r.classList.toggle('on',on);"
    "r.querySelector('button').setAttribute('aria-pressed',on);"
    "for(const g of document.querySelectorAll('g.pin'))"
    "if(g.dataset.pid===r.dataset.pid)g.classList.toggle('on',on)})"
)


def _lead(core_lead: float | None, n_core: int, n_none: int) -> str:
    if n_core == 0:
        return '<div class="lead">기준 앰프 없음</div>'
    if core_lead is None:
        return '<div class="lead">기준 앰프 우위 —</div>'
    warn = ' class="warn"' if round(core_lead) < 50 else ""  # 보이는 수로 정한다
    few = "<br>기준 앰프 적음" if n_core < 5 else ""  # 띠 폭(_STRIP_W)에 한 줄로 안 들어간다
    title = f"기준 앰프 {n_core}개가 아래 두 줄 {n_none}개보다 오른쪽에 있을 확률"
    return (
        f'<div class="lead" title="{title}">기준 앰프 우위 <b{warn}>{core_lead:.0f}%</b>{few}</div>'
    )


def _strip(s: ranking.Strip, lanes: dict[str, str], shown: list[ranking.Ranked]) -> str:
    # 가로는 1~99% 구간만 편다 — 튀는 캡처 몇 개가 나머지를 한쪽에 몰아넣지 않게
    lo, hi = (float(v) for v in np.percentile(list(s.values.values()), [1, 99]))

    def out(pid: str) -> bool:
        return not lo <= s.values[pid] <= hi

    def x(pid: str) -> float:
        v = s.values[pid]
        if out(pid):
            return 5.0 if v < lo else _STRIP_W - 5.0
        if hi == lo:
            return _STRIP_W / 2
        return round(5 + (_STRIP_W - 10) * (v - lo) / (hi - lo), 1)

    def y(pid: str) -> float:
        _, top, bottom = _LANES[lanes[pid]]
        jitter = int(pid[:8], 16) / 0xFFFFFFFF  # 같은 캡처는 늘 같은 높이
        return round(top + 3 + (bottom - top - 6) * jitter, 1)

    bands = "".join(
        f'<rect class="lane" x="0" y="{top}" width="{_STRIP_W}" height="{bottom - top}"/>'
        for i, (_, top, bottom) in enumerate(_LANES.values())
        if i % 2 == 0
    )
    # 핵심이 맨 위 겹
    order = sorted(lanes, key=lambda p: -list(_LANES).index(lanes[p]))
    dots = "".join(
        f'<circle cx="{x(p)}" cy="{y(p)}" r="{1.3 if _LANES[lanes[p]][0] in (0, 4) else 1.7}" '
        f'class="d{_LANES[lanes[p]][0]}{" out" if out(p) else ""}"/>'
        for p in order
    )
    pins = "".join(
        f'<g class="pin{" on" if i == 0 else ""}" data-pid="{r.profile_id}">'
        f'<rect x="{x(r.profile_id) - 0.4:.1f}" y="0" width="0.8" height="{_STRIP_H}"/>'
        f'<circle cx="{x(r.profile_id)}" cy="{y(r.profile_id)}" r="6.5"/>'
        f'<text class="pn" x="{x(r.profile_id)}" y="{y(r.profile_id) + 2.8:.1f}" '
        f'text-anchor="middle">{r.rank}</text></g>'
        for i, r in enumerate(shown)
    )
    return (
        f'<svg class="strip" width="{_STRIP_W}" height="{_STRIP_H}" role="img" '
        f'aria-label="{_e(s.label)}: 캡처 {len(lanes)}개, 오른쪽이 잘 맞음">'
        f"{bands}{dots}{pins}</svg>"
    )


def _rank_table(out: ranking.Ranking, sp: ranking.Spread) -> str:
    """서열 표: 등급별 위 몇 개 × 서명 항목 백분위. 열 머리마다 그 항목의 띠."""
    scored = {t: [r for r in out.rows if r.tier == t and r.fit is not None] for t in _SHOW}
    shown = [r for t, k in _SHOW.items() for r in scored[t][:k]]
    lane = {
        pid: _TIER_NAMES[t]
        if t
        else "어느 아키타입에도 없음"
        if pid in sp.nowhere
        else "다른 아키타입"
        for pid, t in sp.tiers.items()
    }
    n = {k: list(lane.values()).count(k) for k in _LANES}
    lanes = "".join(
        f'<text x="100%" y="{(top + bottom) / 2 + 3:.0f}" text-anchor="end">{k} {n[k]}</text>'
        for k, (_, top, bottom) in _LANES.items()
    )
    n_none = n["다른 아키타입"] + n["어느 아키타입에도 없음"]
    strips = "".join(
        f"<th>{_strip(s, lane, shown)}{_lead(s.core_lead, n['기준 앰프'], n_none)}</th>"
        for s in sp.strips
    )
    names = "".join(
        f'<th><span class="tip" title="{_e(DESCRIPTOR_INFO[s.descriptor][1])}">{_e(s.label)}</span>'
        f"<br><small>{_e(DESCRIPTOR_INFO[s.descriptor][0])}</small></th>"
        for s in sp.strips
    )
    head = (
        f'<tr><th><svg class="lanes" width="100%" height="{_STRIP_H}">{lanes}</svg></th>'
        f"<th></th>{strips}</tr><tr><th>캡처</th><th>점수</th>{names}</tr>"
    )
    body = ""
    for t, k in _SHOW.items():
        more = f" · 위 {k}개" if len(scored[t]) > k else ""
        body += (
            f'<tr class="g"><td colspan="{2 + len(sp.strips)}">'
            f"{_TIER_NAMES[t]} {len(scored[t])}{more}</td></tr>"
        )
        for r in scored[t][:k]:
            first = r is shown[0]
            on = ' class="on"' if first else ""
            cells = "".join(
                f'<td class="c" style="background:color-mix(in srgb,var(--t1) {p * 0.55:.0f}%,'
                f'transparent)">{p:.0f}</td>'
                for p in r.term_pct
            )
            body += (
                f'<tr data-pid="{r.profile_id}"{on}><td>'
                f'<button type="button" aria-pressed="{"true" if first else "false"}" '
                f'aria-label="{r.rank}번을 띠에 표시">{r.rank}</button> {_e(r.label)}</td>'
                f"<td>{r.fit:.1f}</td>{cells}</tr>"
            )
    legend = (
        '<div class="note">띠 = 결함 없는 앰프 전용 캡처 전부. 오른쪽이 잘 맞는 쪽이다.</div>'
        '<div class="note">가로는 값의 1~99% 구간이다. 빈 고리 = 그 밖의 값(가장자리에 둔다).</div>'
        '<div class="note">기준 앰프 우위 = 기준 앰프가 아래 두 줄보다 오른쪽에 있을 확률. '
        "50%면 못 가른다.</div>"
        '<div class="note">칸 = 후보 중 위치(%). 클수록 이 항목에 잘 맞는다. '
        "행을 누르면 띠에 번호로 표시된다.</div>"
    )
    return (
        f'<table class="rank"><thead>{head}</thead><tbody>{body}</tbody></table>{legend}'
        f"<script>{_PIN_JS}</script>"
    )


# 프로파일 탭의 리지라인(2026-12-02 사용자 확정): 가로 범위·줄 높이·곡선 높이(viewBox 단위)
_RIDGE_X0, _RIDGE_X1, _RIDGE_RH, _RIDGE_TOP, _RIDGE_PEAK = 190, 690, 32, 26, 38
_RIDGE_MIN = 15  # 이보다 적은 줄은 곡선 없이 눈금만
_RIDGE_TIERS = {"1": "기준 앰프만", "2": "같은 계열까지", "3": "일부만 맞음까지"}  # 앞에서 몇 등급


def _fit_label(name: str, room: int = 24) -> str:
    """이름 칸(라틴 약 24자 폭)에 맞게 줄인다. 한글 같은 넓은 글자는 2칸."""
    width = [2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in name]
    if sum(width) <= room:
        return name
    out, used = "", 0
    for c, w in zip(name, width, strict=True):
        if used + w > room - 1:  # '…' 한 칸을 남긴다
            break
        out, used = out + c, used + w
    return out + "…"


def _ridgeline(r: ranking.Ridges, axis_name: str) -> str:
    """줄마다 곡선(높이를 줄마다 맞춘 커널 밀도)과 캡처 하나당 눈금 하나."""
    everyone = np.asarray(r.everyone)
    lo, hi = float(everyone.min()), float(everyone.max())

    def x(v: float) -> float:
        if hi == lo:
            return (_RIDGE_X0 + _RIDGE_X1) / 2
        return round(_RIDGE_X0 + (_RIDGE_X1 - _RIDGE_X0) * (v - lo) / (hi - lo), 1)

    # 띠 폭은 전체 분포에서 한 번 정한다(Silverman) — 줄끼리 모양을 같은 잣대로 비교한다
    q75, q25 = np.percentile(everyone, [75, 25])
    scale = [s for s in (float(everyone.std()), float(q75 - q25) / 1.34) if s > 0]
    bw = 0.9 * min(scale) * len(everyone) ** -0.2 if scale else 0.0
    # 띠 폭보다 촘촘하게 칸을 둔다(띠 폭이 좁으면 121칸으로는 곡선이 깨진다)
    n_grid = math.ceil(min(2000, max(121, 4 * (hi - lo) / bw))) if bw and hi > lo else 0
    grid = np.linspace(lo, hi, n_grid)
    rows = [
        ("전체 · 앰프 전용", r.everyone),
        *r.rows.items(),
        ("어느 아키타입에도 없음", r.untagged),
    ]
    out = []
    for i, (name, values) in enumerate(rows):
        base = _RIDGE_TOP + (i + 1) * _RIDGE_RH
        area = ""
        dens = np.zeros(0)
        if n_grid and len(values) >= _RIDGE_MIN:
            with np.errstate(over="ignore"):  # 아주 좁은 띠 폭: 먼 칸은 inf → exp(-inf) = 0
                z = (grid[:, None] - np.asarray(values)[None, :]) / bw
                dens = np.exp(-0.5 * z**2).sum(1)
        if dens.size and dens.max() > 0:  # 무리가 칸 사이에 끼어 밀도가 모두 0이면 눈금만
            dens /= dens.max()
            pts = " ".join(
                f"{x(float(g))},{base - _RIDGE_PEAK * d:.1f}"
                for g, d in zip(grid, dens, strict=True)
            )
            area = f'<polygon class="ridge-area" points="{x(lo)},{base} {pts} {x(hi)},{base}"/>'
        ticks = "".join(
            f'<rect class="tick" x="{x(v) - 0.4:.1f}" y="{base + 2}" width="0.8" height="5"/>'
            for v in values
        )
        top = " ridge-all" if i == 0 else ""
        shown = _fit_label(name)
        tip = "" if shown == name else f"<title>{_e(name)}</title>"  # 줄였으면 전체는 툴팁으로
        out.append(
            f'<g class="ridge{top}"><text x="{_RIDGE_X0 - 10}" y="{base - 4}" text-anchor="end">'
            f"{_e(shown)} {len(values)}{tip}</text>{area}{ticks}</g>"
        )
    axis_y = _RIDGE_TOP + len(rows) * _RIDGE_RH + 18
    marks = np.linspace(lo, hi, 5) if hi > lo else np.array([lo])
    axis = "".join(
        f'<rect class="grid" x="{x(float(m)) - 0.3:.1f}" y="{_RIDGE_TOP}" width="0.6" '
        f'height="{axis_y - 10 - _RIDGE_TOP}"/>'
        f'<text x="{x(float(m))}" y="{axis_y}" text-anchor="middle">{m:.1f}</text>'
        for m in marks
    )
    title = (
        f'<text class="axis-title" x="{(_RIDGE_X0 + _RIDGE_X1) / 2}" y="{axis_y + 16}" '
        f'text-anchor="middle">{_e(axis_name)}</text>'
    )
    return (
        f'<svg class="ridges" width="100%" viewBox="0 0 700 {axis_y + 24}" role="img" '
        f'aria-label="{_e(axis_name)} 분포: 전체·아키타입별·태그 없음">'
        f"{axis}{''.join(out)}{title}</svg>"
    )


class App:
    def __init__(self, store: Store) -> None:
        self.store = store

    # ---- 페이지 ----

    def _clip(self, q: dict) -> str | None:
        """요청의 DI 클립 이름 — 목록에 있는 이름만 받는다. 없으면 기본 클립(미설정이면 None)."""
        name = (q.get("di") or [""])[0]
        if not name:
            return render.default_di_name(self.store)
        if name not in render.di_clips(self.store):
            raise HttpError(HTTPStatus.NOT_FOUND, f"없는 DI 클립: {name!r}")
        return name

    def guide(self, q: dict) -> bytes:
        """전체 흐름과 용어. 평가·조정 전에도 뜬다 — 그때는 수치 자리에 '아직 없음'이다."""
        clip = self._clip(q)
        config = self.store.read_state("config") or {}
        # 평가나 Gate 0 조정 전에는 셀 것이 없다. 그 밖의 에러(깨진 상태 파일)는 덮지 않는다
        if "library_dir" not in config or self.store.read_calibration("gate0") is None:
            review = defects = "아직 없음"
        else:
            profiles = pipeline.list_profiles(self.store)
            judg = pipeline.gate0_judgments(self.store, profiles)
            review = f"확인 필요 {sum(d.verdict == 'needs_review' for d in judg.values())}개"
            bad = pipeline.qtech_defects(self.store, profiles)
            defects = f"결함 {sum(map(bool, bad.values()))}개"
        status = {
            "캐비넷 확인": review,
            "결함 검사": defects,
            "태그": f"캡처 {len(ranking.load_tags(self.store))}개",
            "골든 표시": f"골든 {sum(len(a.goldens) for a in archetypes.load(self.store))}개",
        }
        steps = "".join(
            "<li><b>"
            + (name if url is None else f'<a href="{_e(_with_di(url, clip))}">{name}</a>')
            + f'</b> <small class="gear">{who}</small>'
            + (f' <span class="status">{_e(status[name])}</span>' if name in status else "")
            + f'<div>{what}</div><div class="why">{why}</div></li>'
            for name, who, what, why, url in GUIDE_STEPS
        )
        terms = "".join(f"<dt>{_e(term)}</dt><dd>{text}</dd>" for term, text in GUIDE_TERMS)
        body = f'<ol class="steps">{steps}</ol><h2>용어</h2><dl>{terms}</dl>'
        return _page("안내", body, clip)

    def index(self, q: dict) -> bytes:
        clip = self._clip(q)
        profiles = pipeline.list_profiles(self.store)
        judg = pipeline.gate0_judgments(self.store, profiles)
        scores = pipeline.qtech_scores(self.store, profiles)
        defects = pipeline.qtech_defects(self.store, profiles)
        rows = []
        for p in profiles:
            verdict = judg[p.profile_id].verdict if p.profile_id in judg else ""
            # Gate 0이 needs_review·cab이면 포함(included)이어도 서열에 들지 않는다 — 판정을 보인다
            status = verdict if verdict in ("needs_review", "cab") else p.admission.status.value
            qt = scores.get(p.profile_id, {}).get(pipeline.RANK_MV)
            # 결함 캡처는 포함 상태지만 추천·골든에서 빠진다 — 사유 칸에 걸린 지표를 보인다
            reason = p.admission.reason or _defect_note(defects.get(p.profile_id, ()))
            row = (
                f'<tr data-status="{status}"><td>{_e(p.path.parent.name)}/{_e(p.path.name)}'
                f"{_gear(p.metadata)}</td>"
                f"<td>{_STATUS_NAMES[status]}</td><td>{_e(reason)}</td>"
                f"<td>{REF_LABELS[p.label] if p.label else ''}</td>"
                f"<td>{_STATUS_NAMES[verdict] if verdict else ''}</td>"
                f"<td>{'' if qt is None else f'{qt.q:.1f}'}</td></tr>"
            )
            rows.append((-1.0 if qt is None else qt.q, row))
        rows.sort(key=lambda r: r[0], reverse=True)  # Q_tech 높은 순, 점수 없는 것은 뒤
        head = "<tr><th>파일</th><th>상태</th><th>사유</th><th>라벨</th><th>캐비넷 확인</th>"
        body = "".join(r for _, r in rows)
        table = (
            f"<h2>파일 ({len(profiles)})</h2>{_qtech_stale_note(self.store, profiles)}"
            f"<table>{head}<th>기술 품질</th></tr>{body}</table>"
        )
        body = _unmeasured_note(profiles) + self._ridge_section(q, clip, defects) + table
        return _page("프로파일", body, clip)

    def _ridge_section(self, q: dict, clip: str | None, defects: dict) -> str:
        descriptor = (q.get("d") or ["drive_slope"])[0]
        if descriptor not in ranking.DESCRIPTORS:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"없는 측정값: {descriptor!r}")
        t = (q.get("t") or ["2"])[0]
        if t not in _RIDGE_TIERS:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"t는 {', '.join(_RIDGE_TIERS)} 중 하나: {t!r}")
        try:
            r = ranking.ridges(self.store, defects, descriptor, ranking.TIERS[: int(t)])
        except ValueError as e:  # 태그·아키타입 파일이 틀려도 파일 표는 보인다 — 이유를 적는다
            return f'<h2>아키타입별 분포</h2><p class="note">{_e(f"분포 꺼짐: {e}")}</p>'

        def select(name: str, label: str, opts: dict[str, str], current: str) -> str:
            o = "".join(
                f'<option value="{_e(k)}"{" selected" if k == current else ""}>{_e(v)}</option>'
                for k, v in opts.items()
            )
            return f'<label>{label} <select name="{name}">{o}</select></label>'

        pick = (
            '<form method="get"><p>'
            + select(
                "d", "측정값", {d: DESCRIPTOR_INFO[d][0] for d in ranking.DESCRIPTORS}, descriptor
            )
            + " "
            + select("t", "등급", _RIDGE_TIERS, t)
            + f" {_hidden_di(clip)}<button>보기</button></p></form>"
            + '<p class="note">{}: {}</p>'.format(*map(_e, DESCRIPTOR_INFO[descriptor]))
        )
        if not r.everyone:
            n = '<p class="note">그릴 캡처가 없다(결함 없는 앰프 전용 캡처 0개).</p>'
            return f"<h2>아키타입별 분포</h2>{pick}{n}"
        notes = (
            "결함 없는 앰프 전용 캡처만. 열 때마다 지금 데이터로 다시 그린다. 순위와 무관하다.",
            "곡선은 줄마다 높이를 맞췄다. 눈금 하나가 캡처 하나.",
            f"{_RIDGE_MIN}개 미만인 줄은 눈금만 그린다.",
        )
        svg = _ridgeline(r, DESCRIPTOR_INFO[descriptor][0])
        return f"<h2>아키타입별 분포</h2>{pick}{svg}" + "".join(
            f'<p class="note">{n}</p>' for n in notes
        )

    def gate0(self, q: dict) -> bytes:
        clip = self._clip(q)
        profiles = pipeline.list_profiles(self.store)
        judg = pipeline.gate0_judgments(self.store, profiles)
        inputs, warn = _render_inputs(self.store, clip)
        items = []
        for p in profiles:
            d = judg.get(p.profile_id)
            if d is None or d.verdict != "needs_review":
                continue
            m = d.measurement
            src = _with_di("/audio/" + p.profile_id, clip)
            items.append(
                f'<li><span class="desc">{_e(p.path.name)}{_gear(p.metadata)} '
                f"라벨 {REF_LABELS[p.label] if p.label else ''}"
                f" · 고역 기울기 {m.slope_db_per_oct:.1f} dB/oct"
                f" · 캐비넷 울림 흔적 {m.cep_peak_db:.1f} dB"
                f"{_peak(self.store, inputs, p.profile_id)}"
                f"</span> {_audio(src)}"
                '<form method="post" action="/gate0/decide">'
                f'<input type="hidden" name="profile_id" value="{p.profile_id}">{_hidden_di(clip)}'
                '<button name="decision" value="pass">앰프 전용</button>'
                '<button name="decision" value="cab">캐비넷 포함</button></form></li>'
            )
        queue = (
            f'<ul class="rows">{"".join(items)}</ul>'
            if items
            else '<p class="note">확인할 캡처가 없다.</p>'
        )
        body = (
            f"{_picker(self.store, clip, {})}{warn}{_unmeasured_note(profiles)}"
            f"{_ref_section(self.store, clip, inputs)}{REVIEW_HELP}{queue}"
        )
        return _page("캐비넷 확인", body, clip)

    def gate0_decide(self, form: dict) -> bytes:
        decision = _one(form, "decision")
        if decision not in ("pass", "cab"):
            raise HttpError(HTTPStatus.BAD_REQUEST, f"결정은 pass|cab: {decision!r}")
        clip = self._clip(form)  # 저장하기 전에 확인한다
        _, ir_sha = render.reference_ir(self.store)
        pipeline.decide_gate0(self.store, _one(form, "profile_id"), decision, ir_sha)
        return _page("결정 저장", f'<a href="{_e(_with_di("/gate0", clip))}">돌아가기</a>', clip)

    def archetypes_page(self, q: dict) -> bytes:
        clip = self._clip(q)
        profiles = pipeline.list_profiles(self.store)
        usable = pipeline.usable_qtech(self.store, profiles)
        meta = {p.profile_id: p.metadata for p in profiles}
        defects = pipeline.qtech_defects(self.store, profiles)
        items = archetypes.load(self.store)
        name = (q.get("archetype") or [None])[0]
        if name is not None and name not in {a.name for a in items}:
            raise HttpError(HTTPStatus.NOT_FOUND, f"없는 아키타입: {name}")
        show_all = "all" in q
        counts = ranking.counts(self.store, defects)  # 고른 탭과 상관없이 태그 파일 전체를 검사한다
        tagged = any(counts.values())  # 태그가 없으면 탭 없이 전체 목록이다
        if name is None and tagged and not show_all:
            name = items[0].name
        on_tab = tagged and not show_all
        # '전체' 탭에서 지정하면 그 탭으로 돌아온다
        back = '<input type="hidden" name="all" value="1">' if show_all else ""

        inputs, warn = _render_inputs(self.store, clip)

        def row(pid: str, text: str, pick: str, why: str = "") -> str:
            """후보 한 줄. `text`·`pick`(아키타입을 정하는 칸이나 상태 글)은 이미 HTML이다."""
            note = (
                f"기술 품질 {usable[pid]:.1f}" if pid in usable else _e(_defect_note(defects[pid]))
            )
            reason = f' <small class="why">{_e(why)}</small>' if why else ""
            peak = _peak(self.store, inputs, pid)
            return (
                f'<li><span class="desc">{text}{_gear(meta[pid])} {note}{reason}{peak}'
                f"</span> {_audio(_with_di('/audio/' + pid, clip))}{pick}</li>"
            )

        def form(pid: str, archetype: str) -> str:
            return (
                '<form method="post" action="/golden">'
                f'<input type="hidden" name="profile_id" value="{pid}">{_hidden_di(clip)}{back}'
                f"{archetype}<button>골든 지정</button></form>"
            )

        if on_tab:
            out = ranking.rank(self.store, name, defects)
            hidden = f'<input type="hidden" name="archetype" value="{_e(name)}">'
            rows = "".join(
                row(
                    r.profile_id,
                    _e(
                        f"{'순위 없음' if r.rank is None else r.rank}. {r.label}"
                        f" — {_TIER_NAMES[r.tier]}"
                        + ("" if r.fit is None else f" · {r.fit:.1f}점")  # 정렬에 쓴 자릿수
                    ),
                    " 골든으로 지정됨"
                    if r.golden
                    else ""
                    if r.defects
                    else form(r.profile_id, hidden),
                    r.why,
                )
                for r in out.rows
            )
            a = next(x for x in items if x.name == name)
            ranks = [str(r.rank) for r in out.rows if r.golden and r.rank is not None]
            unlisted = len(a.goldens) - sum(r.golden for r in out.rows)  # '전체' 탭에서 지정한 것
            notes = [
                f"{a.description} · 골든 {len(a.goldens)}개",
                f"순서는 등급({' > '.join(_TIER_NAMES[t] for t in ranking.TIERS)})이 먼저, "
                "그다음 점수다.",
                f"점수는 {' · '.join(out.terms)}에서 후보 중 위치(%)의 평균이다. "
                "귀로 확인하지 않았다."
                if out.terms
                else "이 아키타입은 소리 점수가 없다.",
                f"골든의 순위: {', '.join(ranks)}" if ranks else "",
                f"순위에 없는 골든 {unlisted}개(이 아키타입의 태그가 없다)." if unlisted else "",
                f"라이브러리 밖이거나 측정 안 된 태그 {out.stale}개는 건너뛰었다."
                if out.stale
                else "",
            ]
            sp = ranking.spread(self.store, name, defects) if out.terms else None
            table = (
                _rank_table(out, sp) if sp and sp.tiers else ""
            )  # 띠에 놓을 캡처가 없으면 표도 없다
            section = (
                f"<h2>{_e(name)} 후보 ({len(out.rows)})</h2>"
                + "".join(f'<p class="note">{_e(n)}</p>' for n in notes if n)
                + f'{table}<ul class="rows">{rows}</ul>'
            )
        else:
            opts = "".join(f"<option>{_e(a.name)}</option>" for a in items)
            select = f'<select name="archetype">{opts}</select>'
            cands = "".join(row(pid, _e(pid[:12]), form(pid, select)) for pid in usable)
            section = f'<h2>후보</h2><ul class="rows">{cands}</ul>'

        def tab(url: str, text: str, current: bool) -> str:
            if current:
                return f"<b>{_e(text)}</b>"
            return f'<a href="{_e(_with_di(url, clip))}">{_e(text)}</a>'

        if tagged:
            tabs = [
                tab(
                    f"/archetypes?archetype={quote(a.name, safe='')}",
                    f"{a.name} ({counts[a.name]})",
                    on_tab and a.name == name,
                )
                for a in items
            ]
            tabs.append(tab("/archetypes?all=1", f"전체 ({len(usable)})", not on_tab))
            head = f'<p class="tabs">{"".join(tabs)}</p>'
        else:  # 탭이 없을 때만 아키타입 목록을 보인다 — 같은 이름이 두 번 나오지 않게
            ignored = len(ranking.load_tags(self.store))  # 태그는 있는데 쓸 것이 하나도 없다
            head = (
                "<ul>"
                + "".join(
                    f"<li>{_e(a.name)} — {_e(a.description)} (골든 {len(a.goldens)})</li>"
                    for a in items
                )
                + "</ul>"
                + (
                    f'<p class="note">태그가 붙은 캡처 {ignored}개 모두 라이브러리 밖이거나 '
                    "측정 안 돼 건너뛰었다.</p>"
                    if ignored
                    else ""
                )
            )
        keep = {"all": "1"} if show_all else {"archetype": name} if name else {}
        stale = _qtech_stale_note(self.store, profiles)
        body = (
            f"{_picker(self.store, clip, keep)}{warn}{_unmeasured_note(profiles)}{stale}"
            f"{head}{section}"
        )
        return _page("추천·골든", body, clip)

    def golden(self, form: dict) -> bytes:
        clip = self._clip(form)  # 저장하기 전에 확인한다
        name = _one(form, "archetype")
        archetypes.set_golden(self.store, name, _one(form, "profile_id"))
        tab = "all=1" if "all" in form else f"archetype={quote(name, safe='')}"
        back = _with_di(f"/archetypes?{tab}", clip)
        return _page("골든 지정됨", f'<a href="{_e(back)}">돌아가기</a>', clip)

    # ---- 오디오 ----

    def _wav(self, pid: str, clip: str | None) -> bytes:
        by_id = {p.profile_id: p for p in pipeline.list_profiles(self.store)}
        if pid not in by_id:
            raise HttpError(HTTPStatus.NOT_FOUND, f"없는 프로파일: {pid}")
        rec = render.render(by_id[pid].path, LISTEN_MV, self.store, profile_id=pid, clip=clip)
        data = rec.path.read_bytes()  # 보낼 수 있는 소리만 재생 기록에 남긴다
        listening.append_listening(
            self.store,
            "play",
            {"profile_id": pid, "ir_sha256": rec.ir_sha256, "di_sha256": rec.di_sha256},
        )
        return data

    def audio(self, pid: str, q: dict) -> bytes:
        return self._wav(pid, self._clip(q))

    def gate0_ref_audio(self, q: dict) -> bytes:
        """기준 예시 재생. 파일은 폴더 목록에서 번호로만 찾는다(요청 값을 경로에 잇지 않는다)."""
        kind, cab, clip = _one(q, "kind"), _one(q, "cab"), self._clip(q)
        files, cab_ir = _refs(self.store)
        if kind not in files:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"kind는 {'|'.join(files)}: {kind!r}")
        if cab not in ("0", "1"):
            raise HttpError(HTTPStatus.BAD_REQUEST, f"cab은 0|1: {cab!r}")
        path = _pick(files[kind], _int(q, "index"))
        extra = None
        if cab == "1":
            if kind != "amp":
                raise HttpError(HTTPStatus.BAD_REQUEST, "cab=1은 kind=amp에서만 된다")
            if cab_ir is None:
                raise ValueError(f"합성용 캐비넷 IR이 없다 — {REF_DIR}/cab_ir/에 WAV를 둘 것")
            extra = cab_ir
        rec = render.render(path, LISTEN_MV, self.store, clip=clip, extra_ir=extra)
        data = rec.path.read_bytes()  # 보낼 수 있는 소리만 재생 기록에 남긴다
        listening.append_listening(
            self.store,
            "reference_play",  # 라이브러리 프로파일의 `play`와 섞지 않는다
            {
                "profile_id": rec.profile_id,
                "ir_sha256": rec.ir_sha256,
                "di_sha256": rec.di_sha256,
                "extra_ir_sha256": rec.extra_ir_sha256,
            },
        )
        return data


def _one(d: dict, key: str) -> str:
    v = d.get(key)
    if not v or not v[0]:
        raise HttpError(HTTPStatus.BAD_REQUEST, f"{key} 필요")
    return v[0]


def _int(d: dict, key: str) -> int:
    v = _one(d, key)
    if not (v.isascii() and v.isdigit()):  # isdigit()만으로는 '²'도 참이다
        raise HttpError(HTTPStatus.BAD_REQUEST, f"{key}는 0 이상 정수: {v!r}")
    return int(v)


def _pick(seq, i: int):
    if i >= len(seq):
        raise HttpError(HTTPStatus.BAD_REQUEST, f"범위 밖 인덱스 {i} (0~{len(seq) - 1})")
    return seq[i]


def make_server(store: Store, port: int = PORT) -> ThreadingHTTPServer:
    app = App(store)
    gets: dict[str, Callable[[dict], bytes]] = {
        "/guide": app.guide,
        "/": app.index,
        "/gate0": app.gate0,
        "/archetypes": app.archetypes_page,
        "/gate0-ref-audio": app.gate0_ref_audio,
    }
    posts: dict[str, Callable[[dict], bytes]] = {
        "/gate0/decide": app.gate0_decide,
        "/golden": app.golden,
    }

    class Handler(BaseHTTPRequestHandler):
        def end_headers(self) -> None:
            # 표준 라이브러리가 직접 만드는 오류 응답(501·400 등)도 여기를 지난다
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")  # 남의 페이지가 틀에 넣지 못하게
            super().end_headers()

        def _send(self, status: int, ctype: str, body: bytes) -> None:
            with suppress(BrokenPipeError, ConnectionResetError):  # 클라이언트가 끊었다
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def _dispatch(self, fn: Callable[[], bytes], ctype: str) -> None:
            # 응답을 다 만든 뒤 한 번만 보낸다 — 보내다 끊긴 연결에 다시 보내지 않는다
            status, text = 200, "text/plain; charset=utf-8"
            try:
                body = fn()
            except HttpError as e:
                status, ctype, body = e.status, text, str(e).encode()
            except (ValueError, OSError) as e:
                # 설정 누락(기준 IR·DI 없음)·읽을 수 없는 파일은 409, 입력 오류도 사유를 남긴다
                status, ctype, body = 409, text, str(e).encode()
            except Exception:
                traceback.print_exc()  # 사유는 서버 로그에만 — 응답에 경로·traceback을 싣지 않는다
                status, ctype, body = 500, text, b"internal server error"
            self._send(status, ctype, body)

        def _trusted(self) -> bool:
            """DNS rebinding(Host)과 다른 사이트의 폼 제출(Origin)을 막는다."""
            own = f"{HOST}:{cast(tuple[str, int], self.server.server_address)[1]}"
            origin = self.headers.get("Origin")
            return self.headers.get("Host") == own and origin in (None, f"http://{own}")

        def do_GET(self) -> None:
            if not self._trusted():
                self._send(403, "text/plain; charset=utf-8", b"forbidden")
                return
            u = urlsplit(self.path)
            q = parse_qs(u.query)
            if u.path.startswith("/audio/"):
                pid = u.path.removeprefix("/audio/")
                self._dispatch(lambda: app.audio(pid, q), "audio/wav")
            elif u.path == "/gate0-ref-audio":
                self._dispatch(lambda: gets[u.path](q), "audio/wav")
            elif u.path in gets:
                self._dispatch(lambda: gets[u.path](q), "text/html; charset=utf-8")
            else:
                self._send(404, "text/plain; charset=utf-8", b"not found")

        def do_POST(self) -> None:
            if not self._trusted():
                self._send(403, "text/plain; charset=utf-8", b"forbidden")
                return
            u = urlsplit(self.path)
            if u.path in posts:
                self._dispatch(lambda: posts[u.path](self._form()), "text/html; charset=utf-8")
            else:
                self._send(404, "text/plain; charset=utf-8", b"not found")

        def _form(self) -> dict:
            length = self.headers.get("Content-Length", "0")
            if not (length.isascii() and length.isdigit()):
                raise HttpError(HTTPStatus.BAD_REQUEST, f"Content-Length는 0 이상 정수: {length!r}")
            if int(length) > MAX_FORM_BYTES:  # 읽기 전에 거절한다
                too_large = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
                raise HttpError(too_large, f"본문은 {MAX_FORM_BYTES}바이트까지: {length}")
            return parse_qs(self.rfile.read(int(length)).decode())

        def log_message(self, *args) -> None:
            pass

    return ThreadingHTTPServer((HOST, port), Handler)
