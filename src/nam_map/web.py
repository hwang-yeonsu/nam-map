"""nam-map 화면. 표준 라이브러리 `http.server`로 127.0.0.1에만 바인드한다.

화면: 추천(/archetypes), 라이브러리(/), 캐비넷 확인(/gate0), 안내(/guide). 페이지마다 HTML 한
파일이고 스타일과 스크립트 하나가 그 안에 있다(외부 자원 없음).

듣기: 행마다 재생 단추가 있고, 소리는 화면 아래 재생 막대 하나에서 난다. 단추를 누르기 전에는 소리를
요청하지 않는다 — `/audio/*`·`/gate0-ref-audio`는 부를 때마다 재생 기록을 남긴다. 같은 클립의 다른
캡처로 바꾸면 듣던 위치에서 이어 듣는다. 모든 재생은 `render.render`를 거치고 기록에 기준 IR·DI
sha256이 남는다. 기준 IR·DI가 없으면 재생은 409다. 듣는 DI 클립은 옆 막대에서 고르고(`?di=<이름>`),
화면의 링크·재생·저장이 모두 그 클립을 따른다.

저장(POST): 캐비넷 확인 결정(/gate0/decide)과 골든 지정·해제(/golden). 저장하면 303으로 그 화면에
돌아간다. 스크립트는 fetch로 보내고 돌아온 화면의 본문만 바꿔 끼운다 — 재생이 끊기지 않는다.
POST·재생의 오류는 사유를 담은 text/plain이고, 화면(GET)의 오류는 사유를 담은 HTML 화면이다.

/gate0의 '기준 예시'는 `<store.root>/gate0_reference/`에서 읽는다: `amp/*.nam`(앰프 전용 캡처),
`amp_cab/*.nam`(풀 리그 캡처 — Amp + Cab), `cab_ir/*.wav`(선택 — 이름순 첫 파일로 앰프 전용
캡처에 캐비넷 IR을 한 번 더 건 소리를 합성한다). 두 폴더에서 이름이 같은 파일은 같은 앰프로
보고 한 카드에 묶는다. 라이브러리 밖 폴더라 점수·순위·추천·확인 필요 목록에 들지 않는다.

/archetypes가 추천 화면이다. 추천 = 요구사항(아키타입)에 가까운 순서(`ranking.rank`: 의미 등급 →
소리 점수). 탭 하나에 아키타입 하나(`?archetype=이름`, 고르지 않으면 첫 아키타입), 한 프로파일이
여러 탭에 있어도 된다. 전체 목록은 `?all=1` 탭이다. 골든은 서열에서 귀로 확인한 캡처의 표시(별)일
뿐 계산에 쓰지 않고, 목록에서 빠지지 않는다. 결함 검사에 걸린 후보는 순위 없이 끝에 나오고 걸린
지표만 보이며 별이 없다. 태그(state `tags.json`)가 없으면 탭 없이 전체 목록만 보인다.

캡처 이름은 `ranking.display_names`(태그의 이름, 없으면 '톤 제목 / 캡처 이름')를 쓴다.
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
from typing import Literal, cast
from urllib.parse import parse_qs, quote, urlsplit

import numpy as np

from nam_map import archetypes, listening, pipeline, ranking, render
from nam_map.nam_file import read_nam
from nam_map.store import Store

HOST = "127.0.0.1"
PORT = 8766  # anagram-tone-maker의 `cli.py studio` 기본 포트(8765)와 겹치지 않게
MAX_FORM_BYTES = 64 * 1024  # 이 화면의 폼은 ID·이름 몇 개뿐이다
HTML_TYPE, TEXT_TYPE = "text/html; charset=utf-8", "text/plain; charset=utf-8"
NAV = (
    ("/archetypes", "추천"),
    ("/", "라이브러리"),
    ("/gate0", "캐비넷 확인"),
    ("/guide", "안내"),
)
REF_DIR = "gate0_reference"
# 하위 폴더 → 재생기 이름
REF_LABELS = {"amp": "앰프 전용 캡처", "amp_cab": "풀 리그 캡처(Amp + Cab)"}
REF_CAB = "앰프 전용 캡처 + 캐비넷 IR(합성)"
LISTEN_MV = 1.0  # 화면의 재생과 피크 표시가 같은 서브모델을 본다
PRERENDER_IDLE = "소리 미리 만들기: 새로 0개, 실패 0개"
IR_NOTE = "모든 소리는 기준 캐비넷 IR을 한 번 거칩니다"
PEAK_TIP = "다른 캡처와 같은 크기로 올리면 소리가 깨져서, 깨지지 않을 만큼 낮췄습니다"
QTECH_STALE = "기술 품질 기준을 지금 캡처로 다시 잡지 못해 이전 기준으로 보여 줍니다."
REF_NOTES = (
    "앰프 전용 캡처는 보통의 앰프 소리입니다.",
    "풀 리그 캡처와 합성은 캐비넷이 두 번 걸려 먹먹합니다. 이 먹먹함이 판단 단서입니다.",
)
REVIEW_LEAD = "엔진이 캐비넷이 들었는지 가르지 못한 캡처입니다. 듣고 고르면 바로 저장됩니다."
REVIEW_KEYS = (
    ("앰프 전용", "캐비넷이 없습니다. 추천 대상에 넣습니다."),
    ("캐비넷 포함", "캐비넷이 들어 있습니다. 추천에서 뺍니다."),
)
REVIEW_TIP = (
    "고역이 가파르게 떨어질수록(고역 기울기가 더 큰 음수), 캐비넷 울림 흔적이 클수록 "
    "캐비넷일 가능성이 큽니다."
)
ORDER_NOTE = "순서는 등급(기준 앰프 > 같은 계열 > 일부만 맞음)이 먼저, 그다음 점수입니다."
# 안내(/guide)의 흐름: (이름, 누가, 무엇을 하는지, 왜 하는지, 그 단계의 화면). 명령어는 싣지 않는다
GUIDE_STEPS = (
    (
        "준비",
        "사람",
        "들을 때 쓸 캐비넷 하나와 기타 연주 녹음을 정합니다.",
        "모든 캡처를 같은 조건으로 들어야 소리 차이가 캡처에서만 나옵니다.",
        None,
    ),
    (
        "측정",
        "엔진",
        "캡처마다 시험 신호를 넣어 소리를 숫자로 잽니다. "
        "페달처럼 앰프가 아닌 것은 여기서 빠집니다.",
        "수백 개를 다 들어 볼 수는 없어서, 먼저 숫자로 비교할 수 있게 합니다.",
        "/",
    ),
    (
        "기준 잡기",
        "엔진",
        "라이브러리 전체를 보고 두 가지 기준을 정합니다: "
        "캐비넷이 섞였다고 볼 경계, 그리고 보통 품질.",
        "판정과 점수는 이 기준에 견줘 매깁니다. 보통 품질은 캡처 구성이 바뀌면 다시 잽니다.",
        None,
    ),
    (
        "캐비넷 확인",
        "사람",
        "캐비넷이 들었는지 엔진이 가르지 못한 캡처를 직접 듣고 정합니다.",
        "캐비넷이 이미 든 캡처를 쓰면 캐비넷이 두 번 걸려 먹먹해지므로, 추천에서 빼야 합니다.",
        "/gate0",
    ),
    (
        "결함 검사",
        "엔진",
        "심하게 망가진 캡처를 측정값으로 걸러 냅니다.",
        "일부러 심어 본 가장 강한 결함만큼 나쁜 캡처는 추천에서 뺍니다. 귀로 들을 필요가 없습니다.",
        None,
    ),
    (
        "태그",
        "에이전트",
        "캡처 이름과 회로 계보를 읽어, 어느 아키타입에 얼마나 가까운지 등급을 답니다.",
        "엔진은 숫자만 재고 어떤 앰프인지는 모릅니다. 한 캡처가 여러 아키타입에 들 수 있습니다.",
        None,
    ),
    (
        "추천",
        "엔진",
        "아키타입마다 캡처를 등급이 먼저, 그다음 소리 점수 순으로 세웁니다.",
        "요구사항에 가장 가까운 캡처가 위에 옵니다. "
        "소리 점수는 그 아키타입 특징을 Metric으로 잰 것입니다.",
        "/archetypes",
    ),
    (
        "골든 표시",
        "사람",
        "추천 위쪽을 듣고 마음에 드는 캡처에 별을 붙입니다.",
        "즐겨찾기입니다. 추천 계산에는 쓰지 않습니다. "
        "표시한 캡처가 위쪽에 있는지로 순서가 귀와 맞는지 봅니다.",
        "/archetypes",
    ),
)
GUIDE_TERMS = (
    ("프로파일", "장비(앰프·페달 등) 소리를 본뜬 파일 하나. 캡처라고도 합니다."),
    (REF_LABELS["amp"], "캐비넷 없이 앰프만 본뜬 것. 점수와 추천은 이것만 씁니다."),
    (REF_LABELS["amp_cab"], "캐비넷까지 함께 본뜬 것. 캐비넷 확인에서 걸러 냅니다."),
    ("기준 IR", "모든 재생에 한 번 거는 캐비넷 하나."),
    ("DI 클립", "재생에 쓰는 기타 연주 녹음. 옆 막대의 '들을 클립'에서 고릅니다."),
    (
        "입력 맞춤",
        "캡처 파일에 녹음 기준 입력 세기가 적혀 있으면 모두 같은 세기로 친 소리로 들려줍니다. "
        "Metric도 같은 세기로 잽니다.",
    ),
    (
        "낮춰 재생",
        "모든 소리는 같은 크기로 맞춰 들려줍니다. 그 크기에서 소리가 깨지는 캡처만 "
        "깨지지 않을 만큼 낮추고, 낮춘 양을 캡처 옆에 적습니다.",
    ),
    ("캐비넷 확인", "캡처에 캐비넷이 들었는지 가르는 판정."),
    (
        "기술 품질",
        "캡처의 기술 결함을 잰 값. 심하게 나쁜 캡처는 추천에서 빠집니다. "
        "0~100 점수는 참고로만 보여 줍니다.",
    ),
    ("아키타입", "목표로 삼는 톤의 이름표(예: 80년대 하드록 크런치)."),
    ("등급", "캡처가 아키타입의 기준 앰프와 얼마나 가까운지: 기준 앰프 > 같은 계열 > 일부만 맞음."),
    (
        "아키타입 특징",
        "아키타입다운 소리를 Metric과 방향(높음·낮음)으로 적은 항목. "
        "표 머리에 마우스를 올리면 들어 보는 법이 나옵니다.",
    ),
    ("Metric", "캡처를 재서 계산한 소리 값(왜곡량, 대역 크기, 팜뮤트 지속 등)."),
    ("골든", "추천에서 듣고 고른 캡처의 표시(즐겨찾기). 추천 계산에는 쓰지 않습니다."),
)
# 화면 용어(2026-12-05 사용자 결정): 저장 값·명령·주소는 그대로 두고 보이는 이름만 바꾼다
_TIER_NAMES = {"핵심": "기준 앰프", "계열": "같은 계열", "약함": "일부만 맞음"}
# 라이브러리 표의 상태(data-status → 보이는 이름). 한 캡처에 하나: 포함 여부·캐비넷 판정·결함
_STATUS_NAMES = {
    "usable": "추천 대상",
    "needs_review": "확인 필요",
    "cab": "캐비넷 포함",
    "defect": "결함",
    "unmeasured": "측정 전",
    "excluded": "제외",
    "failed": "읽기 실패",
}
_KIND_NAMES = {**REF_LABELS, "pedal": "페달", "studio": "스튜디오 장비"}
_DEFECT_NAMES = {  # 결함 검사 선(qtech.FAIL_LINE)이 있는 지표만 걸린다
    "asr_db": "앨리어싱(거친 고음 잡음)",
    "ring_peak_db": "링잉(초고역에서 삐 하는 소리)",
    "tail_dropout_ratio": "꼬리 끊김(소리 끝이 뚝 끊김)",
}
_EVEN_ODD = (
    "배음 중 짝수 쪽이 많은지 홀수 쪽이 많은지. 높으면 둥글고 따뜻하며, 낮으면 거칠고 날이 섭니다. "
    "길게 울리는 음의 소리 결을 들어 보세요."
)
# Metric → (이름, 마우스를 올리면 나오는 설명: 높고 낮음이 어떻게 들리는지와 클립에서 무엇을 들을지)
DESCRIPTOR_INFO = {
    "thd-30": (
        "아주 약하게 칠 때 왜곡",
        "아주 살살 쳤을 때 소리가 지글거리는 정도. 높으면 살살 쳐도 크런치가 남고, "
        "낮으면 깨끗합니다. 가장 여리게 친 음이 깨끗한지 들어 보세요.",
    ),
    "thd-20": (
        "약하게 칠 때 왜곡",
        "가볍게 쳤을 때 소리가 지글거리는 정도. 높을수록 일그러집니다. "
        "가볍게 친 음이 지글거리는지 들어 보세요.",
    ),
    "even_odd-20": ("짝수·홀수 배음(약하게)", _EVEN_ODD),
    "thd-10": (
        "세게 칠 때 왜곡",
        "힘주어 쳤을 때 소리가 지글거리는 정도. 높을수록 일그러집니다. "
        "세게 친 코드가 일그러지는지 들어 보세요.",
    ),
    "even_odd-10": ("짝수·홀수 배음(세게)", _EVEN_ODD),
    "thd-3": (
        "아주 세게 칠 때 왜곡",
        "있는 힘껏 쳤을 때 소리가 지글거리는 정도. 높을수록 일그러집니다. "
        "가장 세게 친 음이 얼마나 깨지는지 들어 보세요.",
    ),
    "thd_max": (
        "가장 센 왜곡",
        "살살부터 세게까지 칠 때 가장 많이 일그러진 정도. 낮을수록 세게 쳐도 깨끗합니다. "
        "세게 친 코드가 깨지는지 들어 보세요.",
    ),
    "drive_slope": (
        "세기에 따른 왜곡 변화",
        "살살 칠 때와 세게 칠 때의 왜곡 차이. 크면 피킹 세기로 클린과 크런치를 오가고, "
        "작으면 세기와 상관없이 소리가 비슷합니다. 약하게 친 곳과 세게 친 곳의 차이를 들어 보세요.",
    ),
    "even_odd_avg": ("짝수·홀수 배음(평균)", _EVEN_ODD),
    "palm_low": (
        "팜뮤트 저음 길이",
        "팜뮤트로 저음 줄을 쳤을 때 저음이 남는 시간. 짧으면 리프가 또렷하게 끊기고, "
        "길면 묵직하게 울립니다. 빠른 팜뮤트 리프에서 음이 뭉개지는지 들어 보세요.",
    ),
    "palm_upmid": (
        "팜뮤트 고중음 길이 1~4 kHz",
        "팜뮤트로 쳤을 때 어택 대역(1~4 kHz)이 남는 시간. 짧으면 '척' 하고 바로 끊기고, "
        "길면 끝이 끌립니다. 팜뮤트 리프에서 어택 뒤 소리가 얼마나 빨리 사라지는지 들어 보세요.",
    ),
    "palm_high": (
        "팜뮤트 고음 길이 4~12 kHz",
        "팜뮤트로 쳤을 때 고음(4~12 kHz)이 남는 시간. 길면 끊어 친 음 사이에도 치찰음이 남고, "
        "짧으면 깔끔하게 끊깁니다. 빠른 팜뮤트 리프 사이에 쉭 소리가 남는지 들어 보세요.",
    ),
    "touch_chord": (
        "세게 칠수록 밝아지는 정도",
        "코드를 1 dB 세게 칠 때 소리 중심이 몇 % 올라가는지. 크면(양수) 세게 칠수록 밝아지고, "
        "0 근처면 세기와 상관없이 비슷하고, 작으면(음수) 세게 칠수록 어두워집니다. "
        "약하게 친 코드와 세게 친 코드를 견줘 들어 보세요.",
    ),
    "low": (
        "저음 60~150 Hz",
        "저음 줄의 무게감. 높으면 두툼하지만 지나치면 웅웅거리고, 낮으면 단단하고 가볍습니다. "
        "낮은 음이 웅웅거리는지 가벼운지 들어 보세요.",
    ),
    "lowmid": (
        "저중음 300~630 Hz",
        "소리의 몸통이 생기는 대역. 낮으면(딥) 맑고 트이고, 높으면 두껍지만 먹먹해집니다. "
        "코드가 탁하게 뭉치는지 들어 보세요.",
    ),
    "mid750": (
        "중음 620~1000 Hz",
        "소리가 앞으로 나오는 대역. 높으면 노래하듯 또렷하고, 낮으면(스쿱) 가운데가 파인 "
        "메탈 소리가 됩니다. 리드 단음이 앞으로 나오는지 들어 보세요.",
    ),
    "upmid": (
        "고중음 1.5~3.4 kHz",
        "피킹 순간의 또렷함(어택)이 나오는 대역. 높으면 음이 하나하나 튀어나오지만 지나치면 "
        "귀가 따갑고, 낮으면 부드럽습니다. 빠른 단음이 하나하나 들리는지 들어 보세요.",
    ),
    "bite": (
        "바이트 2.5~4.3 kHz",
        "코드에 붙는 까칠하게 무는 느낌. 높으면 공격적으로 뚫고 나오고, 낮으면 순합니다. "
        "코드를 친 순간 까칠하게 무는지 들어 보세요.",
    ),
    "air": (
        "초고역 6~11.5 kHz",
        "반짝임과 공기감. 높으면 밝지만 쉭쉭거림도 커지고, 낮으면 차분하고 따뜻합니다. "
        "클린 코드의 반짝임이나 디스토션의 치찰음을 들어 보세요.",
    ),
}


def _svg(paths: str, cls: str = "i") -> str:
    """선 아이콘 하나(16px, 선 굵기 1.5). 글자 색을 따른다."""
    return (
        f'<svg class="{cls}" width="16" height="16" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true">{paths}</svg>'
    )


_ICONS = {
    "/archetypes": _svg(
        '<path d="M10 6h11M10 12h11M10 18h11M4 6h1v4M4 10h2M6 18H4c0-1 2-2 2-3s-1-1.5-2-1"/>'
    ),
    "/": _svg('<path d="m16 6 4 14M12 6v14M8 8v12M4 4v16"/>'),
    "/gate0": _svg(
        '<rect width="16" height="20" x="4" y="2" rx="2"/><circle cx="12" cy="14" r="4"/>'
        '<path d="M12 6h.01M12 14h.01"/>'
    ),
    "/guide": _svg(
        '<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/>'
        '<path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>'
    ),
}
_PLAY_ICONS = _svg('<path d="M7 4v16l13-8z" fill="currentColor"/>', "i i-play") + _svg(
    '<path d="M8 5v14M16 5v14" stroke-width="3"/>', "i i-pause"
)
_STAR = _svg(
    '<path d="m12 2.5 2.9 6 6.6.9-4.8 4.6 1.2 6.5L12 17.4l-5.9 3.1 1.2-6.5-4.8-4.6 6.6-.9z"/>'
)

# 속성 선택자 값에는 따옴표를 쓰지 않는다 — 이 글자들도 페이지 HTML의 일부다
_STYLE = """
:root{color-scheme:light dark;
--bg:#fafafa;--side:#f4f4f5;--card:#fff;--raised:#f4f4f5;
--fg:#171717;--fg2:#525252;--muted:#737373;--line:rgb(23 23 23/.08);--line2:rgb(23 23 23/.15);
--accent:#1b64be;--on-accent:#fff;--lamp:#338ced;--warn:#b42318;
--t1:#1b64be;--t2:#338ced;--t3:#84b9f3;
--shadow:0 1px 2px rgb(0 0 0/.05);--float:0 8px 24px rgb(0 0 0/.08);
--font:system-ui,-apple-system,"Segoe UI","Apple SD Gothic Neo","Noto Sans KR","Malgun Gothic",
sans-serif;
--mono:ui-monospace,"SF Mono","Cascadia Mono",Consolas,"D2Coding",monospace;
--ease:cubic-bezier(.22,1,.36,1)}
@media (prefers-color-scheme:dark){:root{
--bg:#141415;--side:#0f0f10;--card:#19191b;--raised:#232325;
--fg:#ededed;--fg2:#a1a1a6;--muted:#85858b;--line:rgb(237 237 237/.08);--line2:rgb(237 237 237/.15);
--accent:#6aabf1;--on-accent:#171717;--lamp:#519ced;--warn:#f97066;
--t1:#6aabf1;--t2:#257de0;--t3:#1757ac;
--shadow:none;--float:0 8px 24px rgb(0 0 0/.45)}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/20px var(--font);
-webkit-font-smoothing:antialiased}
a{color:inherit}
h1,h2,h3{margin:0;font-weight:500}
h1{font-size:28px;line-height:34px}h2{font-size:18px;line-height:24px}
h3{font-size:15px;line-height:20px}
p{margin:0}
button,select,input{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
select,input[type=search]{height:36px;padding:0 10px;border:1px solid var(--line2);
border-radius:8px;background:var(--card);min-width:0}
.app{display:grid;grid-template-columns:248px minmax(0,1fr);min-height:100vh}
.side{position:sticky;top:0;height:100vh;overflow:auto;display:flex;flex-direction:column;
gap:24px;padding:20px 12px;background:var(--side);border-right:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:10px;padding:4px 12px;font-size:16px;
line-height:24px;font-weight:600;text-decoration:none}
.lamp{display:inline-block;flex:none;width:8px;height:8px;border-radius:50%;
background:var(--lamp);box-shadow:inset 0 0 0 1px rgb(0 0 0/.2)}
.nav{display:flex;flex-direction:column;gap:2px}
.nav a{display:flex;align-items:center;gap:10px;height:36px;padding:0 12px;border-radius:8px;
color:var(--fg2);text-decoration:none;transition:background .15s var(--ease),color .15s var(--ease)}
.nav a:hover{background:var(--raised);color:var(--fg)}
.nav a[aria-current=page]{background:var(--card);color:var(--fg);
box-shadow:var(--shadow),inset 0 0 0 1px var(--line)}
.nav .i{flex:none;color:var(--muted)}.nav a[aria-current=page] .i{color:var(--accent)}
.nav .count{margin-left:auto;padding:0 6px;border-radius:6px;background:var(--raised);
font:12px/20px var(--mono);color:var(--fg2)}
.clip{display:flex;flex-direction:column;gap:8px;margin-top:auto;padding:12px;border-radius:12px;
background:var(--card);box-shadow:inset 0 0 0 1px var(--line)}
.clip label,.hint{font-size:12px;line-height:16px;color:var(--muted)}
.clip select{width:100%}
main{padding:32px 40px 120px;max-width:1360px;min-width:0}
.head{display:flex;flex-direction:column;gap:6px;margin-bottom:24px}
.sub{color:var(--fg2);font-size:15px;line-height:22px}
.card{margin-bottom:24px;padding:20px 24px;border-radius:14px;background:var(--card);
box-shadow:var(--shadow),inset 0 0 0 1px var(--line);min-width:0}
.card-head{display:flex;flex-direction:column;gap:4px;margin-bottom:16px}
h2 .n,h3 .n{margin-left:6px;font:13px/20px var(--mono);color:var(--muted)}
.note{color:var(--muted);font-size:13px;line-height:20px}
.notice{margin-bottom:16px;padding:10px 14px;border-radius:10px;background:var(--raised);
color:var(--fg2);font-size:13px;line-height:20px}
.notice.bad{color:var(--warn)}
.empty{padding:24px 0;color:var(--muted);text-align:center}
.err{padding:12px 14px;border-radius:10px;background:var(--raised);color:var(--fg2);
font:13px/20px var(--mono);white-space:pre-wrap;overflow-wrap:anywhere}
.links{display:flex;gap:16px;margin-top:16px}
.links a{color:var(--accent)}
.scroll{overflow-x:auto}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:24px}
.stat{display:flex;flex-direction:column;gap:6px;padding:16px 20px;border-radius:12px;
background:var(--card);box-shadow:var(--shadow),inset 0 0 0 1px var(--line);text-decoration:none}
.stat .label{color:var(--fg2);font-size:13px}
.stat .fig{font-size:28px;line-height:32px;font-weight:500;font-variant-numeric:tabular-nums}
.stat .cap{color:var(--muted);font-size:12px;line-height:16px}
a.stat:hover{box-shadow:var(--shadow),inset 0 0 0 1px var(--line2)}a.stat .fig{color:var(--accent)}
.controls{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;margin-bottom:12px}
.controls label{display:flex;align-items:center;gap:8px;color:var(--fg2);font-size:13px}
.toolbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
.toolbar[hidden]{display:none}
.toolbar input{flex:1 1 240px}.toolbar .count{margin-left:auto;color:var(--muted);font-size:13px}
.table{width:100%;border-collapse:collapse;font-size:13px;line-height:18px}
.table th{text-align:left;font-weight:400;color:var(--muted);padding:8px 12px;
border-bottom:1px solid var(--line2);white-space:nowrap}
.table td{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
.table tr:last-child td{border-bottom:0}
.table td:first-child{min-width:16em}.table .name{display:block}
.file{display:block;color:var(--muted);font:12px/16px var(--mono);overflow-wrap:anywhere}
.num{text-align:right;font-family:var(--mono);font-variant-numeric:tabular-nums;white-space:nowrap}
.st{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.st::before{content:"";width:6px;height:6px;border-radius:50%;background:var(--muted);opacity:.5}
.st-usable::before{background:var(--accent);opacity:1}
.st-needs_review::before{background:none;box-shadow:inset 0 0 0 1.5px var(--fg);opacity:1}
.rows{list-style:none;margin:0;padding:0}
.row{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;min-height:60px;padding:10px 0;
border-top:1px solid var(--line)}
.rows>.row:first-child{border-top:0}
.rk{flex:none;width:28px;text-align:right;color:var(--muted);font:13px/20px var(--mono)}
.who{flex:1 1 260px;min-width:0;display:flex;flex-direction:column;gap:2px}
.name{font-weight:500;overflow-wrap:anywhere}
.row.playing .name::before,.ref-row.playing .what::before{content:"";display:inline-block;
width:8px;height:8px;margin-right:8px;border-radius:50%;background:var(--lamp);
box-shadow:inset 0 0 0 1px rgb(0 0 0/.2)}
.meta{display:flex;flex-wrap:wrap;gap:2px 12px;color:var(--fg2);font-size:13px;line-height:18px}
.why{color:var(--muted);font-size:13px;line-height:18px}
.peak{color:var(--fg2);white-space:nowrap}
.peak::before{content:"↓ ";color:var(--muted)}
.acts{display:flex;align-items:center;gap:8px;margin-left:auto}
.play,.star{flex:none;display:grid;place-items:center;width:36px;height:36px;border-radius:50%;
cursor:pointer;transition:background .15s var(--ease),border-color .15s var(--ease),
color .15s var(--ease)}
.play{border:1px solid var(--line2);background:var(--card)}
.play:hover{border-color:var(--fg2)}
.play .i-pause,.play[aria-pressed=true] .i-play{display:none}
.play[aria-pressed=true] .i-pause{display:block}
.play[aria-pressed=true]{background:var(--fg);border-color:var(--fg);color:var(--bg)}
.star{border:0;background:none;color:var(--muted)}
.star:hover{color:var(--fg);background:var(--raised)}
.star[aria-pressed=true]{color:var(--accent)}.star[aria-pressed=true] svg{fill:currentColor}
.decide,.pick{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.decide button,.pick button{height:32px;padding:0 14px;border-radius:8px;cursor:pointer;
white-space:nowrap}
.pick select{height:32px}
.pick button{border:1px solid var(--line2);background:var(--raised)}
button[value=pass]{background:var(--fg);border:1px solid var(--fg);color:var(--bg)}
button[value=cab]{background:transparent;border:1px dashed var(--fg2)}
button:disabled{opacity:.5;cursor:progress}
.tabs{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:24px}
.tab{flex:none;display:flex;align-items:center;gap:6px;height:32px;padding:0 12px;border-radius:8px;
color:var(--fg2);text-decoration:none;white-space:nowrap;
transition:background .15s var(--ease),color .15s var(--ease)}
a.tab:hover{background:var(--raised);color:var(--fg)}
.tab[aria-current=page]{background:var(--card);color:var(--fg);
box-shadow:var(--shadow),inset 0 0 0 1px var(--line2)}
.tab .n{font:12px/16px var(--mono);color:var(--muted)}
.arch-head{display:flex;flex-direction:column;gap:6px;margin-bottom:20px}
.arch-head .desc{color:var(--fg2);max-width:72ch}
.arch-list{list-style:none;margin:0 0 24px;padding:0;display:grid;gap:8px}
.arch-list li{display:flex;flex-wrap:wrap;gap:4px 12px}
.arch-list b{font-weight:500}.arch-list span{color:var(--fg2)}
.refs{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px}
.ref{display:grid;grid-row:span 3;grid-template-rows:subgrid;gap:0;min-width:0;padding:16px 20px;
border-radius:12px;background:var(--card);box-shadow:var(--shadow),inset 0 0 0 1px var(--line)}
.ref h3{padding-bottom:8px;overflow-wrap:anywhere}
.cap{display:flex;flex-direction:column;padding:4px 0;border-top:1px solid var(--line)}
.ref-row{display:flex;align-items:center;gap:10px;min-height:52px}
.ref-row .who{flex:1 1 auto}.what{color:var(--fg)}
.none{padding:16px 0;color:var(--muted);font-size:13px}
.keys{display:grid;grid-template-columns:max-content 1fr;gap:4px 16px;margin:8px 0}
.keys dt{font-weight:500}.keys dd{margin:0;color:var(--fg2)}
.steps{list-style:none;counter-reset:s;margin:0 0 32px;padding:0}
.steps li{counter-increment:s;display:grid;grid-template-columns:28px 1fr;column-gap:12px;
row-gap:4px;padding:16px 0;border-top:1px solid var(--line)}
.steps li:first-child{border-top:0}
.steps li::before{content:counter(s);grid-row:span 3;color:var(--muted);font:13px/22px var(--mono)}
.steps li>div{grid-column:2}
.step-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px}
.step-head b{font-size:15px;font-weight:500}.step-head a{color:var(--accent)}
.step-head small{padding:0 6px;border-radius:6px;background:var(--raised);color:var(--fg2);
font-size:12px;line-height:20px}
.status{color:var(--accent);font-size:13px}
.steps .why{font-size:14px;line-height:20px}
.terms{display:grid;grid-template-columns:max-content 1fr;gap:12px 24px;margin:0}
.terms dt{font-weight:500}.terms dd{margin:0;color:var(--fg2)}
.player{position:fixed;left:248px;right:0;bottom:0;z-index:10;display:flex;align-items:center;
gap:16px;padding:12px 24px;background:var(--card);border-top:1px solid var(--line2);
box-shadow:var(--float)}
.player[hidden]{display:none}
.player .lamp{background:var(--raised);box-shadow:inset 0 0 0 1px var(--line2)}
.player.on .lamp{background:var(--lamp);box-shadow:inset 0 0 0 1px rgb(0 0 0/.2)}
.now{flex:1 1 auto;min-width:0;display:flex;flex-direction:column}
#now-name{font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#now-sub{color:var(--muted);font-size:12px;line-height:16px}
.player audio{flex:0 1 440px;min-width:180px;height:36px}
.toast{position:fixed;right:24px;bottom:88px;z-index:11;max-width:min(480px,calc(100vw - 48px));
padding:10px 14px;border-radius:10px;background:var(--fg);color:var(--bg);box-shadow:var(--float);
font-size:13px;line-height:18px;white-space:pre-line;overflow-wrap:anywhere}
.toast[hidden]{display:none}
.rank{border-collapse:collapse;font-size:13px;line-height:18px}
.rank th,.rank td{padding:4px 6px;text-align:left;vertical-align:bottom;font-weight:400}
.rank thead tr:first-child th{vertical-align:top}
.rank thead tr:last-child th{color:var(--fg2);padding-bottom:8px;
border-bottom:1px solid var(--line2)}
.rank th small{color:var(--muted);font-size:12px}
.rank tr[data-pid] td:first-child{min-width:14em}
.rank td.c{text-align:center;font:12px/18px var(--mono);font-variant-numeric:tabular-nums}
.rank tr.g td{color:var(--muted);font-size:12px;padding-top:14px}
.rank tr[data-pid]{cursor:pointer}.rank tr[data-pid]:hover td:first-child{color:var(--accent)}
.rank tr.on td:first-child{font-weight:500}
.rank button{min-width:28px;height:24px;margin-right:4px;padding:0 6px;border-radius:6px;
border:1px solid var(--line2);background:var(--card);font:12px/16px var(--mono);cursor:pointer}
.rank button[aria-pressed=true]{background:var(--fg);border-color:var(--fg);color:var(--bg)}
.rank svg.lanes{min-width:130px}.rank svg.strip{overflow:visible}
.rank svg text{fill:var(--muted);font-size:10px}
.rank svg text.pn{fill:var(--bg);font-size:8px;font-weight:600}
.lane{fill:var(--raised)}.d0,.d4{fill:var(--muted);opacity:.45}
.d1{fill:var(--t1)}.d2{fill:var(--t2)}.d3{fill:var(--t3)}
circle.out{fill:none;stroke:var(--fg2);stroke-width:.7}
g.pin{display:none}g.pin.on{display:inline}.pin rect,.pin circle{fill:var(--fg)}
.pin rect{opacity:.5}
.lead{margin-top:4px;color:var(--muted);font-size:12px;line-height:16px}
.lead b{color:var(--fg);font-weight:500}.lead b.warn{color:var(--warn)}
.legend{display:flex;flex-direction:column;gap:2px;margin-top:16px}
.tip{cursor:help;text-decoration:underline dotted;text-underline-offset:3px}
.ridges{display:block;min-width:560px;margin:8px 0;overflow:visible}
.ridges text{fill:var(--fg2);font-size:11px}.ridges .axis-title{fill:var(--muted)}
.ridges .grid{fill:var(--line2)}
.ridge-area{fill:var(--t1);fill-opacity:.22;stroke:var(--t1);stroke-width:1}
.tick{fill:var(--t1);opacity:.8}
.ridge-all .ridge-area{fill:var(--muted);stroke:var(--muted)}.ridge-all .tick{fill:var(--muted)}
@media (max-width:900px){
.app{grid-template-columns:minmax(0,1fr)}
.side{position:static;height:auto;flex-direction:row;flex-wrap:wrap;align-items:center;
gap:8px 12px;padding:12px 16px;border-right:0;border-bottom:1px solid var(--line)}
.brand{padding:4px 0}
.nav{order:3;flex-direction:row;width:100%;overflow-x:auto;gap:4px}
.nav a{flex:none;height:32px;padding:0 10px}
.tabs{flex-wrap:nowrap;overflow-x:auto}
.clip{flex-direction:row;align-items:center;margin:0 0 0 auto;padding:0;background:none;
box-shadow:none}
.clip label,.clip .hint{display:none}.clip select{width:auto;max-width:200px}
main{padding:20px 16px 120px}
h1{font-size:24px;line-height:30px}
.card{padding:16px}
.stats{grid-template-columns:repeat(2,minmax(0,1fr))}
.player{left:0;padding:10px 16px;gap:12px}.player audio{flex-basis:200px;min-width:140px}
.acts{margin-left:0}.rk~.acts{margin-left:40px}
.terms{grid-template-columns:minmax(0,1fr)}.terms dd{margin-bottom:8px}}
"""

# 스크립트 하나가 화면 전체를 맡는다(문서에 위임) — fetch로 바꿔 끼운 본문에서도 그대로 돈다
_JS = """
(()=>{
const $=s=>document.querySelector(s);
const audio=$('#audio'),bar=$('#player'),toast=$('#toast'),blobs=new Map();
let current=null;
function say(text){
  toast.textContent=text;toast.hidden=false;
  clearTimeout(say.t);say.t=setTimeout(()=>{toast.hidden=true},6000);
}
function clipOf(src){return new URL(src,location.href).searchParams.get('di')}
function mark(){
  const on=!audio.paused;
  bar.classList.toggle('on',on);
  for(const b of document.querySelectorAll('button.play')){
    const mine=on&&b.dataset.src===current;
    b.setAttribute('aria-pressed',String(mine));
    const row=b.closest('.row,.ref-row');if(row)row.classList.toggle('playing',mine);
  }
}
async function load(src){
  if(!blobs.has(src)){
    const r=await fetch(src);
    if(!r.ok)throw new Error(await r.text());
    blobs.set(src,URL.createObjectURL(await r.blob()));
  }
  return blobs.get(src);
}
async function play(b){
  const src=b.dataset.src;
  if(src===current&&audio.src){if(audio.paused)audio.play();else audio.pause();return}
  const at=current&&!audio.ended&&clipOf(current)===clipOf(src)?audio.currentTime:0;
  current=src;audio.pause();
  $('#now-name').textContent=b.dataset.name;$('#now-sub').textContent='불러오는 중';
  bar.hidden=false;
  try{
    const url=await load(src);
    if(current!==src)return;
    audio.src=url;
    if(at){
      const seek=()=>{audio.currentTime=Math.min(at,audio.duration)};
      audio.addEventListener('loadedmetadata',seek,{once:true});
    }
    $('#now-sub').textContent=clipOf(src)||'';
    await audio.play();
  }catch(e){
    if(current===src){current=null;$('#now-sub').textContent='재생할 수 없습니다'}
    say(e.message||String(e));
  }
  mark();
}
for(const t of ['play','pause','ended'])audio.addEventListener(t,mark);
function filter(){
  const q=$('#search'),f=$('#filter');if(!q||!f)return;
  const text=q.value.trim().toLowerCase();let n=0;
  for(const r of document.querySelectorAll('tr[data-status]')){
    const show=(!f.value||r.dataset.status===f.value)&&(!text||r.dataset.name.includes(text));
    r.hidden=!show;n+=show;
  }
  $('#shown').textContent=n;
}
function init(){
  for(const el of document.querySelectorAll('[data-js]'))el.hidden=false;
  filter();mark();
}
document.addEventListener('click',e=>{
  const b=e.target.closest('button.play');if(b){play(b);return}
  const r=e.target.closest('table.rank tr[data-pid]');if(!r)return;
  const on=!r.classList.contains('on');r.classList.toggle('on',on);
  const pin=r.querySelector('button');if(pin)pin.setAttribute('aria-pressed',String(on));
  for(const g of document.querySelectorAll('g.pin')){
    if(g.dataset.pid===r.dataset.pid)g.classList.toggle('on',on);
  }
});
document.addEventListener('input',e=>{if(e.target.matches('#search,#filter'))filter()});
document.addEventListener('change',e=>{
  if(e.target.matches('select[data-auto]'))e.target.form.requestSubmit();
});
document.addEventListener('submit',async e=>{
  const f=e.target;if(f.method!=='post')return;
  e.preventDefault();
  const body=new URLSearchParams(new FormData(f,e.submitter));
  const done=f.dataset.done,buttons=[...f.querySelectorAll('button')];
  for(const b of buttons)b.disabled=true;
  try{
    const r=await fetch(f.action,{method:'POST',body});
    const text=await r.text();
    const html=(r.headers.get('content-type')||'').includes('html');
    const doc=html?new DOMParser().parseFromString(text,'text/html'):null;
    if(!r.ok){say(doc?doc.querySelector('main').innerText:text);return}
    for(const s of ['#main','#nav'])document.querySelector(s).replaceWith(doc.querySelector(s));
    document.title=doc.title;history.replaceState(null,'',r.url);init();
    if(done)say(done);
  }catch(err){say('저장하지 못했습니다: '+err.message)}
  finally{for(const b of buttons)b.disabled=false}
});
init();
})();
"""

_PLAYER = (
    '<div class="player" id="player" hidden><span class="lamp" aria-hidden="true"></span>'
    '<div class="now"><span id="now-name"></span><span id="now-sub"></span></div>'
    '<audio id="audio" controls preload="none"></audio></div>'
    '<p class="toast" id="toast" role="status" aria-live="polite" hidden></p>'
)


class HttpError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


def _e(x: object) -> str:
    return html.escape(str(x))


def _nav(clip: str | None, path: str | None, pending: int | None) -> str:
    """화면 목록. 캐비넷 확인에는 들어 보고 정할 캡처 수를 붙인다(셀 수 없으면 뺀다)."""
    items = []
    for url, name in NAV:
        current = ' aria-current="page"' if url == path else ""
        count = (
            f'<span class="count" title="확인 필요">{pending}</span>'
            if url == "/gate0" and pending
            else ""
        )
        items.append(
            f'<a href="{_e(_with_di(url, clip))}"{current}>{_ICONS[url]}<span>{name}</span>'
            f"{count}</a>"
        )
    return f'<nav id="nav" class="nav" aria-label="화면">{"".join(items)}</nav>'


def _page(
    title: str,
    body: str,
    *,
    clip: str | None = None,
    path: str | None = None,
    picker: str = "",
    pending: int | None = None,
    sub: str = "",
) -> bytes:
    """화면 틀: 옆 막대(이름·화면 목록·클립 고르기) + 본문 + 재생 막대. 저장소를 읽지 않는다 —
    오류 화면도 이 틀을 쓴다."""
    lead = f'<p class="sub">{sub}</p>' if sub else ""
    side = (
        f'<aside class="side"><a class="brand" href="{_e(_with_di("/", clip))}">'
        f'<span class="lamp" aria-hidden="true"></span>nam-map</a>'
        f"{_nav(clip, path, pending)}{picker}</aside>"
    )
    return (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
        f"<title>{_e(title)} · nam-map</title>"
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<style>{_STYLE}</style></head><body>"
        f'<div class="app">{side}<main id="main"><header class="head"><h1>{_e(title)}</h1>'
        f"{lead}</header>{body}</main></div>{_PLAYER}<script>{_JS}</script></body></html>"
    ).encode()


_ERROR_TITLES = {
    HTTPStatus.BAD_REQUEST: "요청을 처리할 수 없습니다",
    HTTPStatus.NOT_FOUND: "찾을 수 없습니다",
    HTTPStatus.CONFLICT: "아직 열 수 없습니다",
    HTTPStatus.INTERNAL_SERVER_ERROR: "서버 오류가 났습니다",
}


def _error_page(status: int, message: str) -> bytes:
    """화면(GET)의 오류. 사유는 받은 글자 그대로 이스케이프한다 — 요청 값이 들어 있다."""
    title = _ERROR_TITLES.get(HTTPStatus(status), "열 수 없습니다")
    body = (
        f'<p class="err">{_e(message)}</p><p class="links">'
        '<a href="/archetypes">추천으로</a><a href="/guide">안내 보기</a></p>'
    )
    return _page(title, body)


def _defect_note(metrics: tuple[str, ...]) -> str:
    """결함 검사에 걸린 지표 표시. 걸린 것이 없으면 빈 문자열."""
    return f"결함: {', '.join(_DEFECT_NAMES[m] for m in metrics)}" if metrics else ""


def _qtech_stale_note(store: Store, profiles) -> str:
    """기술 품질을 보이는 화면의 한 줄: 지금 구성으로 다시 조정하지 못했으면 알린다."""
    stale = pipeline.qtech_stale(store, profiles)
    return f'<p class="notice">{QTECH_STALE}</p>' if stale else ""


def _unmeasured_note(profiles) -> str:
    """측정 안 된 캡처는 점수·순위·확인 목록에서 조용히 빠진다 — 그 원인을 먼저 한 줄로 알린다."""
    n = sum(not p.measured for p in pipeline.included(profiles))
    text = f"측정하지 않은 캡처 {n}개는 다시 측정할 때까지 순위와 점수에서 빠집니다."
    return f'<p class="notice">{text}</p>' if n else ""


def _capture_names(store: Store, profiles) -> tuple[dict[str, str], str]:
    """(캡처 이름, 알림 HTML). 태그 파일이 틀려도 목록은 보인다 — 태그 이름만 빼고 사유를 알린다."""
    try:
        tags = ranking.load_tags(store)
    except ValueError as e:
        why = f"태그를 읽지 못해 캡처 이름을 태그 없이 보여 줍니다: {e}"
        return ranking.display_names(store, profiles, {}), f'<p class="notice bad">{_e(why)}</p>'
    return ranking.display_names(store, profiles, tags), ""


def _play(src: str, name: str) -> str:
    """재생 단추. 누를 때 스크립트가 `data-src`를 받아 재생 막대에서 튼다(그 전에는 요청 없음)."""
    return (
        f'<button type="button" class="play" data-src="{_e(src)}" data-name="{_e(name)}" '
        f'aria-label="{_e("재생: " + name)}" aria-pressed="false">{_PLAY_ICONS}</button>'
    )


def _render_inputs(store: Store, clip: str | None) -> tuple[tuple[str, str] | None, str]:
    """(피크 표시용 렌더 입력, 알림 HTML). 설정 뒤 IR·DI 파일이 바뀌거나 없어졌으면 표시를 끄고
    사유를 보인다 — 서열·골든 화면은 소리 없이도 쓸 수 있고, 재생은 같은 사유로 409를 낸다."""
    try:
        return render.render_inputs(store, clip), ""
    except (ValueError, OSError) as e:
        return None, f'<p class="notice bad">지금은 재생할 수 없습니다: {_e(str(e))}</p>'


def _peak(store: Store, inputs: tuple[str, str] | None, pid: str, extra: str | None = None) -> str:
    """미리 만든 소리가 피크 때문에 작아졌으면 그 양(HTML). 렌더하지 않는다."""
    rec = None if inputs is None else render.cached(store, pid, LISTEN_MV, *inputs, extra)
    if rec is None or round(rec.peak_reduction_db, 1) == 0:
        return ""
    return f'<span class="peak" title="{PEAK_TIP}">{rec.peak_reduction_db:.1f} dB 낮춰 재생</span>'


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


def _ref_section(store: Store, clip: str | None, inputs: tuple[str, str] | None) -> str:
    """/gate0의 기준 예시 구역. 들을 캡처(`amp/`·`amp_cab/`의 `.nam`)가 없으면 빈 문자열.

    파일 이름마다 카드 하나를 그린다(같은 이름 = 같은 앰프): 위 칸은 앰프 전용 캡처, 아래 칸은
    풀 리그 캡처. 캡처의 `.nam` metadata에 name이 있으면 재생기 아래에 적는다.
    """
    files, cab_ir = _refs(store)
    if not any(files.values()):
        return ""
    index = {kind: {p.name: i for i, p in enumerate(paths)} for kind, paths in files.items()}
    cab_sha = None if cab_ir is None else hashlib.sha256(cab_ir.read_bytes()).hexdigest()

    def player(amp: str, label: str, query: str, note: str, name: str) -> str:
        src = _with_di(f"/gate0-ref-audio?{query}", clip)
        meta = f'<span class="meta">{_e(name)}{note}</span>' if name or note else ""
        return (
            f'<div class="ref-row"><div class="who"><span class="what">{_e(label)}</span>{meta}'
            f"</div>{_play(src, f'{amp} · {label}')}</div>"
        )

    def cap(kind: str, name: str) -> str:
        if name not in index[kind]:
            return '<div class="cap"><p class="none">예시 없음</p></div>'
        i = index[kind][name]
        nf = read_nam(files[kind][i], files[kind][i].parent)
        shown = " ".join(str(nf.metadata.get("name") or "").split())
        amp, pid = Path(name).stem, nf.profile_id
        rows = player(
            amp, REF_LABELS[kind], f"kind={kind}&index={i}&cab=0", _peak(store, inputs, pid), shown
        )
        if kind == "amp" and cab_sha is not None:
            note = _peak(store, inputs, pid, cab_sha)
            rows += player(amp, REF_CAB, f"kind={kind}&index={i}&cab=1", note, "")
        return f'<div class="cap">{rows}</div>'

    cards = "".join(
        f'<article class="ref"><h3>{_e(Path(name).stem)}</h3>'
        f"{cap('amp', name)}{cap('amp_cab', name)}</article>"
        for name in sorted({p.name for paths in files.values() for p in paths})
    )
    notes = "".join(f'<p class="note">{n}</p>' for n in REF_NOTES)
    return (
        f'<section class="card"><div class="card-head"><h2>기준 예시</h2>{notes}</div>'
        f'<div class="refs">{cards}</div></section>'
    )


def _with_di(url: str, clip: str | None) -> str:
    """URL에 DI 클립을 싣는다 — 브라우저가 다른 클립의 렌더를 캐시에서 재생하지 않게 한다."""
    if clip is None:
        return url
    return f"{url}{'&' if '?' in url else '?'}di={quote(clip, safe='')}"


def _hidden_di(clip: str | None) -> str:
    return "" if clip is None else f'<input type="hidden" name="di" value="{_e(clip)}">'


def _picker(store: Store, clip: str | None, path: str, keep: dict[str, str]) -> str:
    """옆 막대의 DI 클립 고르기. 모든 화면의 재생이 고른 클립 하나를 쓴다.

    `keep`은 클립을 바꿔도 지킬 그 화면의 쿼리 값이다. 고르면 바로 바뀐다(스크립트가 없으면 단추).
    """
    default = render.default_di_name(store)
    unset = '<option value="" selected>(기본 클립 미설정)</option>' if clip is None else ""
    opts = unset + "".join(
        f'<option value="{_e(n)}"{" selected" if n == clip else ""}>'
        f"{_e(n)}{' (기본)' if n == default else ''}</option>"
        for n in render.di_clips(store)
    )
    hidden = "".join(
        f'<input type="hidden" name="{_e(k)}" value="{_e(v)}">' for k, v in keep.items()
    )
    return (
        f'<form class="clip" method="get" action="{_e(path)}">{hidden}'
        '<label for="di">들을 클립</label>'
        f'<select id="di" name="di" aria-label="들을 클립" data-auto>{opts}</select>'
        f'<noscript><button>적용</button></noscript><p class="hint">{IR_NOTE}</p></form>'
    )


def _star(pid: str, archetype: str, golden: bool, clip: str | None) -> str:
    """골든 별: 누르면 지정하고, 다시 누르면 해제한다."""
    remove = '<input type="hidden" name="remove" value="1">' if golden else ""
    label = "골든 해제" if golden else "골든으로 지정"
    done = "골든을 해제했습니다" if golden else "골든으로 지정했습니다"
    return (
        f'<form method="post" action="/golden" data-done="{done}">'
        f'<input type="hidden" name="profile_id" value="{pid}">{_hidden_di(clip)}'
        f'<input type="hidden" name="archetype" value="{_e(archetype)}">{remove}'
        f'<button class="star" aria-pressed="{"true" if golden else "false"}" title="{label}" '
        f'aria-label="{label}">{_STAR}</button></form>'
    )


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
STRIP_LEGEND = (
    "띠는 결함 없는 앰프 전용 캡처 전부입니다. 오른쪽일수록 잘 맞습니다.",
    "가로는 값의 1~99% 구간입니다. 빈 고리는 그 밖의 값으로, 가장자리에 둡니다.",
    "기준 앰프 우위는 기준 앰프가 아래 두 줄보다 오른쪽에 있을 확률입니다. 50%면 가르지 못합니다.",
    "칸은 후보 중 위치(%)입니다. 클수록 이 항목에 잘 맞습니다. 행을 누르면 띠에 번호가 표시됩니다.",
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
    """서열 표: 등급별 위 몇 개 × 아키타입 특징 항목 백분위. 열 머리마다 그 항목의 띠."""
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
    legend = "".join(f'<div class="note">{n}</div>' for n in STRIP_LEGEND)
    return (
        f'<div class="scroll"><table class="rank"><thead>{head}</thead><tbody>{body}</tbody>'
        f'</table></div><div class="legend">{legend}</div>'
    )


# 프로파일 탭의 리지라인(2026-12-02 사용자 확정): 가로 범위·줄 높이·곡선 높이(viewBox 단위)
_RIDGE_X0, _RIDGE_X1, _RIDGE_RH, _RIDGE_TOP, _RIDGE_PEAK = 190, 690, 32, 26, 38
_RIDGE_MIN = 15  # 이보다 적은 줄은 곡선 없이 눈금만
_RIDGE_TIERS = {"1": "기준 앰프만", "2": "같은 계열까지", "3": "일부만 맞음까지"}  # 앞에서 몇 등급
RIDGE_NOTES = (
    "결함 없는 앰프 전용 캡처만 그립니다. 순위와는 별개입니다.",
    "곡선 높이는 줄마다 맞췄습니다. 눈금 하나가 캡처 하나입니다.",
    f"캡처가 {_RIDGE_MIN}개 미만인 줄은 눈금만 그립니다.",
)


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
        *((_arch_name(name), values) for name, values in r.rows.items()),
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
    # 오른쪽 끝 숫자는 끝을 맞춘다 — 가운데 맞춤이면 긴 숫자가 그림 밖으로 나가 잘린다
    last = len(marks) - 1 if len(marks) > 1 else -1
    axis = "".join(
        f'<rect class="grid" x="{x(float(m)) - 0.3:.1f}" y="{_RIDGE_TOP}" width="0.6" '
        f'height="{axis_y - 10 - _RIDGE_TOP}"/>'
        f'<text x="{x(float(m))}" y="{axis_y}" '
        f'text-anchor="{"end" if i == last else "middle"}">{m:.1f}</text>'
        for i, m in enumerate(marks)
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


def _library_status(p: pipeline.Profile, verdict: str, defects: dict) -> str:
    """라이브러리 표의 상태 하나: 포함 여부 → 측정 → 캐비넷 판정 → 결함."""
    if p.admission.status.value != "included":
        return p.admission.status.value
    if not verdict:
        return "unmeasured"
    if verdict in ("needs_review", "cab"):
        return verdict
    return "defect" if defects.get(p.profile_id) else "usable"


def _reason(p: pipeline.Profile, status: str, defects: dict) -> str:
    """상태의 사유(글자). gear_type으로 뺀 캡처는 장비 종류를 일반어로 적는다."""
    if status == "defect":
        return _defect_note(defects[p.profile_id])
    reason = p.admission.reason or ""
    kind = reason.removeprefix("gear_type=")
    return f"{_KIND_NAMES.get(kind, kind)} 캡처" if reason.startswith("gear_type=") else reason


def _arch_name(name: str) -> str:
    """아키타입의 보이는 이름. 저장 이름(주소에 쓰는 값)의 밑줄만 띄어 쓴다."""
    return name.replace("_", " ")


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

    def _shell(
        self,
        title: str,
        body: str,
        clip: str | None,
        path: str,
        *,
        keep: dict[str, str] | None = None,
        pending: int | None = None,
        sub: str = "",
    ) -> bytes:
        picker = _picker(self.store, clip, path, keep or {})
        return _page(title, body, clip=clip, path=path, picker=picker, pending=pending, sub=sub)

    @staticmethod
    def _pending(judg: dict) -> int:
        return sum(d.verdict == "needs_review" for d in judg.values())

    def guide(self, q: dict) -> bytes:
        """전체 흐름과 용어. 평가·조정 전에도 뜬다 — 그때는 수치 자리에 '아직 없음'이다."""
        clip = self._clip(q)
        config = self.store.read_state("config") or {}
        # 평가나 Gate 0 조정 전에는 셀 것이 없다. 그 밖의 에러(깨진 상태 파일)는 덮지 않는다
        pending = None
        if "library_dir" not in config or self.store.read_calibration("gate0") is None:
            review = defects = "아직 없음"
        else:
            profiles = pipeline.list_profiles(self.store)
            judg = pipeline.gate0_judgments(self.store, profiles)
            pending = self._pending(judg)
            review = f"확인 필요 {pending}개"
            bad = pipeline.qtech_defects(self.store, profiles)
            defects = f"결함 {sum(map(bool, bad.values()))}개"
        status = {
            "캐비넷 확인": review,
            "결함 검사": defects,
            "태그": f"캡처 {len(ranking.load_tags(self.store))}개",
            "골든 표시": f"골든 {sum(len(a.goldens) for a in archetypes.load(self.store))}개",
        }
        steps = "".join(
            '<li><div class="step-head"><b>'
            + (name if url is None else f'<a href="{_e(_with_di(url, clip))}">{name}</a>')
            + f"</b><small>{who}</small>"
            + (f'<span class="status">{_e(status[name])}</span>' if name in status else "")
            + f'</div><div>{what}</div><div class="why">{why}</div></li>'
            for name, who, what, why, url in GUIDE_STEPS
        )
        terms = "".join(f"<dt>{_e(term)}</dt><dd>{text}</dd>" for term, text in GUIDE_TERMS)
        body = (
            f'<section class="card"><div class="card-head"><h2>흐름</h2></div>'
            f'<ol class="steps">{steps}</ol></section>'
            f'<section class="card"><div class="card-head"><h2>용어</h2></div>'
            f'<dl class="terms">{terms}</dl></section>'
        )
        sub = "수백 개의 앰프 캡처에서 원하는 톤에 가까운 것을 고르기까지의 순서입니다"
        return self._shell("안내", body, clip, "/guide", pending=pending, sub=sub)

    def index(self, q: dict) -> bytes:
        clip = self._clip(q)
        profiles = pipeline.list_profiles(self.store)
        judg = pipeline.gate0_judgments(self.store, profiles)
        scores = pipeline.qtech_scores(self.store, profiles)
        defects = pipeline.qtech_defects(self.store, profiles)
        names, names_note = _capture_names(self.store, profiles)
        rows, statuses = [], Counter[str]()
        for p in profiles:
            verdict = judg[p.profile_id].verdict if p.profile_id in judg else ""
            status = _library_status(p, verdict, defects)
            statuses[status] += 1
            qt = scores.get(p.profile_id, {}).get(pipeline.RANK_MV)
            file = f"{p.path.parent.name}/{p.path.name}"
            name = names[p.profile_id]
            row = (
                f'<tr data-status="{status}" data-name="{_e(f"{name} {file}".lower())}">'
                f'<td><span class="name">{_e(name)}</span><span class="file">{_e(file)}</span></td>'
                f'<td><span class="st st-{status}">{_STATUS_NAMES[status]}</span></td>'
                f"<td>{_e(_reason(p, status, defects))}</td>"
                f"<td>{_e(_KIND_NAMES.get(p.label, p.label)) if p.label else ''}</td>"
                f'<td class="num">{"" if qt is None else f"{qt.q:.1f}"}</td></tr>'
            )
            rows.append((-1.0 if qt is None else qt.q, row))
        rows.sort(key=lambda r: r[0], reverse=True)  # 기술 품질 높은 순, 점수 없는 것은 뒤
        pending = statuses["needs_review"]
        left_out = len(profiles) - statuses["usable"] - pending
        stats = (
            '<div class="stats">'
            f'<div class="stat"><span class="label">캡처</span>'
            f'<span class="fig">{len(profiles)}</span></div>'
            f'<div class="stat"><span class="label">추천 대상</span>'
            f'<span class="fig">{statuses["usable"]}</span>'
            '<span class="cap">결함 없는 앰프 전용 캡처</span></div>'
            f'<a class="stat" href="{_e(_with_di("/gate0", clip))}">'
            '<span class="label">확인 필요</span>'
            f'<span class="fig">{pending}</span><span class="cap">들어 보고 정할 캡처</span></a>'
            f'<div class="stat"><span class="label">추천에서 뺀 캡처</span>'
            f'<span class="fig">{left_out}</span>'
            '<span class="cap">페달·캐비넷 포함·결함 등</span></div></div>'
        )
        options = f'<option value="">전체 {len(profiles)}</option>' + "".join(
            f'<option value="{s}">{name} {statuses[s]}</option>'
            for s, name in _STATUS_NAMES.items()
            if statuses[s]
        )
        toolbar = (
            '<div class="toolbar" data-js hidden>'
            '<input id="search" type="search" placeholder="이름 검색" aria-label="이름 검색">'
            f'<select id="filter" aria-label="상태">{options}</select>'
            f'<span class="count"><span id="shown">{len(profiles)}</span>개</span></div>'
        )
        head = (
            "<tr><th>캡처</th><th>상태</th><th>사유</th><th>종류</th>"
            '<th class="num">기술 품질</th></tr>'
        )
        table = (
            f'<section class="card"><div class="card-head"><h2>캡처 <span class="n">'
            f"{len(profiles)}</span></h2></div>{_qtech_stale_note(self.store, profiles)}"
            f'{toolbar}<div class="scroll"><table class="table"><thead>{head}</thead><tbody>'
            f"{''.join(r for _, r in rows)}</tbody></table></div></section>"
        )
        ridges = self._ridge_section(q, clip, defects)
        body = names_note + _unmeasured_note(profiles) + stats + ridges + table
        sub = "가지고 있는 캡처 전부와 그 상태입니다"
        keep = {k: q[k][0] for k in ("d", "t") if q.get(k)}
        return self._shell("라이브러리", body, clip, "/", keep=keep, pending=pending, sub=sub)

    def _ridge_section(self, q: dict, clip: str | None, defects: dict) -> str:
        descriptor = (q.get("d") or ["drive_slope"])[0]
        if descriptor not in ranking.DESCRIPTORS:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"없는 Metric: {descriptor!r}")
        t = (q.get("t") or ["2"])[0]
        if t not in _RIDGE_TIERS:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"t는 {', '.join(_RIDGE_TIERS)} 중 하나: {t!r}")
        head = '<div class="card-head"><h2>아키타입별 분포</h2>'
        try:
            r = ranking.ridges(self.store, defects, descriptor, ranking.TIERS[: int(t)])
        except ValueError as e:  # 태그·아키타입 파일이 틀려도 파일 표는 보인다 — 이유를 적는다
            return (
                f'<section class="card">{head}</div>'
                f'<p class="notice bad">분포를 그릴 수 없습니다: {_e(str(e))}</p></section>'
            )

        def select(name: str, label: str, opts: dict[str, str], current: str) -> str:
            o = "".join(
                f'<option value="{_e(k)}"{" selected" if k == current else ""}>{_e(v)}</option>'
                for k, v in opts.items()
            )
            return f'<label>{label} <select name="{name}" data-auto>{o}</select></label>'

        pick = (
            '<form class="controls" method="get" action="/">'
            + select(
                "d", "Metric", {d: DESCRIPTOR_INFO[d][0] for d in ranking.DESCRIPTORS}, descriptor
            )
            + select("t", "등급", _RIDGE_TIERS, t)
            + f"{_hidden_di(clip)}<noscript><button>보기</button></noscript></form>"
        )
        tip = f'<p class="note">{_e(DESCRIPTOR_INFO[descriptor][1])}</p>'
        if not r.everyone:
            empty = '<p class="empty">그릴 캡처가 없습니다(결함 없는 앰프 전용 캡처 0개).</p>'
            return f'<section class="card">{head}{tip}</div>{pick}{empty}</section>'
        svg = _ridgeline(r, DESCRIPTOR_INFO[descriptor][0])
        notes = "".join(f'<div class="note">{n}</div>' for n in RIDGE_NOTES)
        return (
            f'<section class="card">{head}{tip}</div>{pick}<div class="scroll">{svg}</div>'
            f'<div class="legend">{notes}</div></section>'
        )

    def gate0(self, q: dict) -> bytes:
        clip = self._clip(q)
        profiles = pipeline.list_profiles(self.store)
        judg = pipeline.gate0_judgments(self.store, profiles)
        inputs, warn = _render_inputs(self.store, clip)
        review = [
            p
            for p in profiles
            if p.profile_id in judg and judg[p.profile_id].verdict == "needs_review"
        ]
        names, names_note = _capture_names(self.store, review)
        items = []
        for p in review:
            m, name = judg[p.profile_id].measurement, names[p.profile_id]
            kind = f"<span>{REF_LABELS[p.label]}</span>" if p.label else ""
            items.append(
                f'<li class="row" id="c-{p.profile_id}"><div class="who">'
                f'<span class="name">{_e(name)}</span><span class="meta">{kind}'
                f"<span>고역 기울기 {m.slope_db_per_oct:.1f} dB/oct</span>"
                f"<span>캐비넷 울림 흔적 {m.cep_peak_db:.1f} dB</span>"
                f"{_peak(self.store, inputs, p.profile_id)}</span></div>"
                f'<div class="acts">{_play(_with_di("/audio/" + p.profile_id, clip), name)}'
                '<form class="decide" method="post" action="/gate0/decide" '
                'data-done="저장했습니다">'
                f'<input type="hidden" name="profile_id" value="{p.profile_id}">{_hidden_di(clip)}'
                '<button name="decision" value="pass">앰프 전용</button>'
                '<button name="decision" value="cab">캐비넷 포함</button></form></div></li>'
            )
        queue = (
            f'<ol class="rows">{"".join(items)}</ol>'
            if items
            else '<p class="empty">확인할 캡처가 없습니다.</p>'
        )
        keys = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in REVIEW_KEYS)
        section = (
            f'<section class="card"><div class="card-head"><h2>확인 필요 <span class="n">'
            f'{len(review)}</span></h2><p class="note">{REVIEW_LEAD}</p>'
            f'<dl class="keys">{keys}</dl><p class="note">{REVIEW_TIP}</p></div>{queue}</section>'
        )
        refs = _ref_section(self.store, clip, inputs)
        body = f"{warn}{names_note}{_unmeasured_note(profiles)}{refs}{section}"
        sub = "캐비넷까지 담긴 캡처를 귀로 가려 추천에서 뺍니다"
        return self._shell("캐비넷 확인", body, clip, "/gate0", pending=len(review), sub=sub)

    def gate0_decide(self, form: dict) -> str:
        decision = _one(form, "decision")
        if decision not in ("pass", "cab"):
            raise HttpError(HTTPStatus.BAD_REQUEST, f"결정은 pass|cab: {decision!r}")
        clip = self._clip(form)  # 저장하기 전에 확인한다
        _, ir_sha = render.reference_ir(self.store)
        pipeline.decide_gate0(self.store, _one(form, "profile_id"), decision, ir_sha)
        return _with_di("/gate0", clip)

    def archetypes_page(self, q: dict) -> bytes:
        clip = self._clip(q)
        profiles = pipeline.list_profiles(self.store)
        usable = pipeline.usable_qtech(self.store, profiles)
        defects = pipeline.qtech_defects(self.store, profiles)
        pending = self._pending(pipeline.gate0_judgments(self.store, profiles))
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
        inputs, warn = _render_inputs(self.store, clip)

        def row(pid: str, label: str, meta: list[str], acts: str, rank: str = "") -> str:
            """후보 한 줄. `meta`·`acts`는 이미 HTML이다."""
            rk = f'<span class="rk">{rank}</span>' if rank else ""
            peak = _peak(self.store, inputs, pid)
            play = _play(_with_di("/audio/" + pid, clip), label)
            return (
                f'<li class="row" id="c-{pid}">{rk}<div class="who">'
                f'<span class="name">{_e(label)}</span>'
                f'<span class="meta">{"".join(meta)}{peak}</span></div>'
                f'<div class="acts">{play}{acts}</div></li>'
            )

        def quality(pid: str) -> str:
            if pid in usable:
                return f"<span>기술 품질 {usable[pid]:.1f}</span>"
            return f"<span>{_e(_defect_note(defects[pid]))}</span>"

        if on_tab:
            assert name is not None
            out = ranking.rank(self.store, name, defects)
            a = next(x for x in items if x.name == name)
            rows = "".join(
                row(
                    r.profile_id,
                    r.label,
                    [
                        f"<span>{_TIER_NAMES[r.tier]}</span>",
                        *([] if r.fit is None else [f"<span>점수 {r.fit:.1f}</span>"]),
                        quality(r.profile_id),
                        *([f'<span class="why">{_e(r.why)}</span>'] if r.why else []),
                    ],
                    "" if r.defects else _star(r.profile_id, name, r.golden, clip),
                    "—" if r.rank is None else str(r.rank),
                )
                for r in out.rows
            )
            ranks = [str(r.rank) for r in out.rows if r.golden and r.rank is not None]
            unlisted = len(a.goldens) - sum(r.golden for r in out.rows)  # '전체' 탭에서 지정한 것
            meta = f"후보 {len(out.rows)} · 골든 {len(a.goldens)}" + (
                f" · 골든의 순위 {', '.join(ranks)}" if ranks else ""
            )
            notes = [
                ORDER_NOTE,
                f"점수는 {' · '.join(out.terms)}에서 후보 중 위치(%)의 평균입니다. "
                "귀로 확인한 값이 아닙니다."
                if out.terms
                else "이 아키타입은 소리 점수가 없습니다.",
            ]
            tail = [
                f"순위에 없는 골든 {unlisted}개는 이 아키타입의 태그가 없습니다."
                if unlisted
                else "",
                f"라이브러리 밖이거나 측정하지 않은 태그 {out.stale}개는 건너뛰었습니다."
                if out.stale
                else "",
            ]
            sp = ranking.spread(self.store, name, defects) if out.terms else None
            chart = (
                '<section class="card"><div class="card-head"><h3>아키타입 특징</h3>'
                '<p class="note">위쪽 후보가 아키타입 특징마다 '
                "전체 후보 중 어디에 있는지 봅니다.</p>"
                f"</div>{_rank_table(out, sp)}</section>"
                if sp and sp.tiers  # 띠에 놓을 캡처가 없으면 표도 없다
                else ""
            )
            listing = (
                f'<ol class="rows">{rows}</ol>'
                if rows
                else '<p class="empty">이 아키타입에 든 캡처가 없습니다.</p>'
            )
            section = (
                f'<section class="arch"><div class="arch-head"><h2>{_e(_arch_name(name))}</h2>'
                f'<p class="desc">{_e(a.description)}</p><p class="note">{meta}</p></div>{chart}'
                f'<section class="card"><div class="card-head"><h3>순위</h3>'
                + "".join(f'<p class="note">{_e(n)}</p>' for n in notes)
                + f"</div>{listing}"
                + "".join(f'<p class="note">{_e(n)}</p>' for n in tail if n)
                + "</section></section>"
            )
        else:
            shown = [p for p in profiles if p.profile_id in usable]
            names = ranking.display_names(self.store, shown)
            opts = "".join(
                f'<option value="{_e(a.name)}">{_e(_arch_name(a.name))}</option>' for a in items
            )

            def pick(pid: str) -> str:
                back = '<input type="hidden" name="all" value="1">' if show_all else ""
                return (
                    '<form class="pick" method="post" action="/golden" '
                    'data-done="골든으로 지정했습니다">'
                    f'<input type="hidden" name="profile_id" value="{pid}">{_hidden_di(clip)}'
                    f'{back}<select name="archetype" aria-label="아키타입">{opts}</select>'
                    "<button>골든 지정</button></form>"
                )

            cands = "".join(row(pid, names[pid], [quality(pid)], pick(pid)) for pid in usable)
            listing = (
                f'<ol class="rows">{cands}</ol>'
                if cands
                else '<p class="empty">추천 대상 캡처가 없습니다.</p>'
            )
            section = (
                f'<section class="card"><div class="card-head"><h2>후보 <span class="n">'
                f"{len(usable)}</span></h2></div>{listing}</section>"
            )

        def tab(url: str, text: str, n: int, current: bool) -> str:
            inner = f'{_e(text)}<span class="n">{n}</span>'
            if current:
                return f'<span class="tab" aria-current="page">{inner}</span>'
            return f'<a class="tab" href="{_e(_with_di(url, clip))}">{inner}</a>'

        if tagged:
            tabs = [
                tab(
                    f"/archetypes?archetype={quote(a.name, safe='')}",
                    _arch_name(a.name),
                    counts[a.name],
                    on_tab and a.name == name,
                )
                for a in items
            ]
            tabs.append(tab("/archetypes?all=1", "전체", len(usable), not on_tab))
            head = f'<nav class="tabs" aria-label="아키타입">{"".join(tabs)}</nav>'
        else:  # 탭이 없을 때만 아키타입 목록을 보인다 — 같은 이름이 두 번 나오지 않게
            ignored = len(ranking.load_tags(self.store))  # 태그는 있는데 쓸 것이 하나도 없다
            head = (
                '<ul class="arch-list">'
                + "".join(
                    f"<li><b>{_e(_arch_name(a.name))}</b><span>{_e(a.description)}</span>"
                    f'<span class="note">골든 {len(a.goldens)}</span></li>'
                    for a in items
                )
                + "</ul>"
                + (
                    f'<p class="notice">태그가 붙은 캡처 {ignored}개 모두 라이브러리 밖이거나 '
                    "측정하지 않아 건너뛰었습니다.</p>"
                    if ignored
                    else ""
                )
            )
        keep = {"all": "1"} if show_all else {"archetype": name} if name else {}
        stale = _qtech_stale_note(self.store, profiles)
        body = f"{warn}{_unmeasured_note(profiles)}{stale}{head}{section}"
        sub = "아키타입마다 요구사항에 가까운 순서로 캡처를 세웁니다"
        return self._shell("추천", body, clip, "/archetypes", keep=keep, pending=pending, sub=sub)

    def golden(self, form: dict) -> str:
        clip = self._clip(form)  # 저장하기 전에 확인한다
        name, pid = _one(form, "archetype"), _one(form, "profile_id")
        remove = (form.get("remove") or [""])[0]
        if remove not in ("", "1"):
            raise HttpError(HTTPStatus.BAD_REQUEST, f"remove는 1이거나 없어야 한다: {remove!r}")
        if remove:
            archetypes.remove_golden(self.store, name, pid)
        else:
            archetypes.set_golden(self.store, name, pid)
        tab = "all=1" if "all" in form else f"archetype={quote(name, safe='')}"
        return _with_di(f"/archetypes?{tab}", clip) + f"#c-{quote(pid, safe='')}"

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
    pages: dict[str, Callable[[dict], bytes]] = {
        "/guide": app.guide,
        "/": app.index,
        "/gate0": app.gate0,
        "/archetypes": app.archetypes_page,
    }
    posts: dict[str, Callable[[dict], str]] = {
        "/gate0/decide": app.gate0_decide,
        "/golden": app.golden,
    }

    class Handler(BaseHTTPRequestHandler):
        def end_headers(self) -> None:
            # 표준 라이브러리가 직접 만드는 오류 응답(501·400 등)도 여기를 지난다
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")  # 남의 페이지가 틀에 넣지 못하게
            super().end_headers()

        def _send(self, status: int, ctype: str, body: bytes, location: str = "") -> None:
            with suppress(BrokenPipeError, ConnectionResetError):  # 클라이언트가 끊었다
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                if location:
                    self.send_header("Location", location)
                self.end_headers()
                self.wfile.write(body)

        def _dispatch(self, fn: Callable[[], object], kind: Literal["page", "audio", "post"]):
            # 응답을 다 만든 뒤 한 번만 보낸다 — 보내다 끊긴 연결에 다시 보내지 않는다
            try:
                out = fn()
            except HttpError as e:
                status, message = int(e.status), str(e)
            except (ValueError, OSError) as e:
                # 설정 누락(기준 IR·DI 없음)·읽을 수 없는 파일은 409, 입력 오류도 사유를 남긴다
                status, message = 409, str(e)
            except Exception:
                traceback.print_exc()  # 사유는 서버 로그에만 — 응답에 경로·traceback을 싣지 않는다
                status, message = 500, "internal server error"
            else:
                match kind:
                    case "page":
                        self._send(200, HTML_TYPE, cast(bytes, out))
                    case "audio":
                        self._send(200, "audio/wav", cast(bytes, out))
                    case "post":  # 저장한 뒤 그 화면으로 돌아간다(새로고침해도 다시 보내지 않게)
                        self._send(303, TEXT_TYPE, b"", location=cast(str, out))
                return
            if kind == "page":
                self._send(status, HTML_TYPE, _error_page(status, message))
            else:
                self._send(status, TEXT_TYPE, message.encode())

        def _trusted(self) -> bool:
            """DNS rebinding(Host)과 다른 사이트의 폼 제출(Origin)을 막는다."""
            own = f"{HOST}:{cast(tuple[str, int], self.server.server_address)[1]}"
            origin = self.headers.get("Origin")
            return self.headers.get("Host") == own and origin in (None, f"http://{own}")

        def do_GET(self) -> None:
            if not self._trusted():
                self._send(403, TEXT_TYPE, b"forbidden")
                return
            u = urlsplit(self.path)
            q = parse_qs(u.query)
            if u.path.startswith("/audio/"):
                pid = u.path.removeprefix("/audio/")
                self._dispatch(lambda: app.audio(pid, q), "audio")
            elif u.path == "/gate0-ref-audio":
                self._dispatch(lambda: app.gate0_ref_audio(q), "audio")
            elif u.path in pages:
                self._dispatch(lambda: pages[u.path](q), "page")
            else:
                self._send(404, HTML_TYPE, _error_page(404, f"없는 주소: {u.path}"))

        def do_POST(self) -> None:
            if not self._trusted():
                self._send(403, TEXT_TYPE, b"forbidden")
                return
            u = urlsplit(self.path)
            if u.path in posts:
                self._dispatch(lambda: posts[u.path](self._form()), "post")
            else:
                self._send(404, TEXT_TYPE, b"not found")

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
