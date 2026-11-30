"""로컬 HTML 화면(계획 3.9). 표준 라이브러리 `http.server`, 127.0.0.1에만 바인드한다.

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

import html
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import numpy as np

from nam_map import archetypes, listening, pipeline, ranking, recommend, render, verify
from nam_map.nam_file import read_nam
from nam_map.store import Store

HOST = "127.0.0.1"
NAV = (
    ("/guide", "안내"),
    ("/", "프로파일"),
    ("/gate0", "Gate 0 확인"),
    ("/archetypes", "추천·골든"),
)
REF_DIR = "gate0_reference"
# 하위 폴더 → 재생기 이름
REF_LABELS = {"amp": "앰프 전용 캡처", "amp_cab": "풀 리그 캡처(Amp + Cab)"}
REF_CAB = "앰프 전용 캡처 + 캐비넷 IR(합성)"
IR_NOTE = '<p class="note">이 화면의 모든 재생은 기준 캐비넷 IR을 한 번 거친 소리다.</p>'
REF_NOTES = (
    '<p class="note">앰프 전용 캡처는 보통의 앰프 소리다. 풀 리그 캡처와 합성은 캐비넷이 두 번 '
    "걸려 먹먹하다 — 이 먹먹함이 판단 단서다.</p>"
)
REVIEW_HELP = (
    "<h2>확인 필요</h2>"
    "<p>엔진이 캐비넷 포함 여부를 정하지 못한 캡처다. 듣고 누르면 바로 저장된다.</p>"
    "<dl><dt>앰프 전용(pass)</dt><dd>캐비넷 없음. 점수·추천 대상에 넣는다.</dd>"
    "<dt>캐비넷 포함(cab)</dt><dd>캐비넷 있음. 대상에서 뺀다.</dd></dl>"
    '<p class="note">기울기가 가파를수록(더 큰 음수), 켑스트럼이 클수록 캐비넷일 가능성이 크다.</p>'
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
        "보통 품질은 캡처가 늘거나 Gate 0 확인이 끝나면 다시 잰다.",
        None,
    ),
    (
        "Gate 0 확인",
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
    (REF_LABELS["amp_cab"], "캐비넷까지 함께 본뜬 것. Gate 0에서 걸러 낸다."),
    ("기준 IR", "듣는 화면의 모든 재생에 한 번 거는 캐비넷 하나."),
    ("DI 클립", "재생에 쓰는 기타 연주 녹음. 화면마다 고를 수 있다."),
    ("Gate 0", "캡처에 캐비넷이 들었는지 가르는 판정."),
    (
        "Q_tech",
        "캡처의 기술 결함을 잰 값. 심하게 나쁜 캡처는 추천에서 빠진다. "
        "0~100 점수는 참고로만 보여 준다.",
    ),
    ("아키타입", "목표로 삼는 톤의 이름표(예: 80년대 하드록 크런치)."),
    ("등급", "캡처가 아키타입의 기준 회로와 얼마나 가까운지: 핵심 > 계열 > 약함."),
    ("골든", "추천에서 듣고 고른 캡처의 표시(즐겨찾기). 추천 계산에는 쓰지 않는다."),
)
# 속성 선택자 값에는 따옴표를 쓰지 않는다 — 이 글자들도 페이지 HTML의 일부다
_STYLE = (
    ":root{color-scheme:light dark;--bg:#f7f7f8;--fg:#1d1f23;--muted:#5c6470;--line:#d3d7dd;"
    "--card:#fff;--alt:#eceef2;--accent:#1a5fb4;--on-accent:#fff}"
    "@media (prefers-color-scheme:dark){:root{--bg:#17191c;--fg:#e4e6ea;--muted:#a3abb6;"
    "--line:#3b4047;--card:#1f2226;--alt:#282c32;--accent:#8ab4f8;--on-accent:#111}}"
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
    ".desc{flex:1 1 240px}.gear{color:var(--muted)}td .gear{display:block}"
    ".play{display:flex;flex-direction:column;font-size:.9rem}"
    "audio{width:280px;max-width:100%;height:36px;vertical-align:middle}"
    "td audio{width:220px;max-width:none}"
    "button,select,input{font:inherit;color:inherit}"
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
    return f"결함: {', '.join(metrics)}" if metrics else ""


def _audio(src: str) -> str:
    return f'<audio controls preload="none" src="{_e(src)}"></audio>'


def _refs(store: Store) -> tuple[dict[str, list[Path]], Path | None]:
    """Gate 0 기준 예시: (종류 → 이름순 `.nam`, 합성용 캐비넷 IR — 이름순 첫 파일, 없으면 None)."""
    base = store.root / REF_DIR
    files = {k: sorted(p for p in (base / k).glob("*.nam") if p.is_file()) for k in REF_LABELS}
    irs = sorted(p for p in (base / "cab_ir").glob("*.wav") if p.is_file())
    return files, irs[0] if irs else None


def _ref_player(label: str, kind: str, index: int, cab: int, clip: str | None) -> str:
    src = _with_di(f"/gate0-ref-audio?kind={kind}&index={index}&cab={cab}", clip)
    return f'<span class="play">{_e(label)} {_audio(src)}</span>'


def _ref_section(store: Store, clip: str | None) -> str:
    """/gate0의 기준 예시 구역. 들을 캡처(`amp/`·`amp_cab/`의 `.nam`)가 없으면 빈 문자열.

    파일 이름마다 카드 하나를 그린다(같은 이름 = 같은 앰프): 위 칸은 앰프 전용 캡처, 아래 칸은
    풀 리그 캡처.
    """
    files, cab_ir = _refs(store)
    if not any(files.values()):
        return ""
    index = {kind: {p.name: i for i, p in enumerate(paths)} for kind, paths in files.items()}

    def cap(kind: str, name: str) -> str:
        if name not in index[kind]:
            return '<div class="cap none">예시 없음</div>'
        i = index[kind][name]
        players = _ref_player(REF_LABELS[kind], kind, i, 0, clip)
        if kind == "amp" and cab_ir is not None:
            players += _ref_player(REF_CAB, kind, i, 1, clip)
        path = files[kind][i]
        return f'<div class="cap">{_gear(read_nam(path, path.parent).metadata)}{players}</div>'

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
    """DI 클립 고르기. 한 페이지의 재생은 모두 고른 클립 하나로 한다(블라인드 X와 보기도 같은 클립).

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


class App:
    def __init__(self, store: Store, band_weights: np.ndarray) -> None:
        self.store = store
        self.w = np.asarray(band_weights)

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
            "Gate 0 확인": review,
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
            status = "needs_review" if verdict == "needs_review" else p.admission.status.value
            qt = scores.get(p.profile_id, {}).get(pipeline.RANK_MV)
            # 결함 캡처는 포함 상태지만 추천·골든에서 빠진다 — 사유 칸에 걸린 지표를 보인다
            reason = p.admission.reason or _defect_note(defects.get(p.profile_id, ()))
            row = (
                f'<tr data-status="{status}"><td>{_e(p.path.parent.name)}/{_e(p.path.name)}'
                f"{_gear(p.metadata)}</td>"
                f"<td>{_e(status)}</td><td>{_e(reason)}</td>"
                f"<td>{_e(p.label or '')}</td><td>{_e(verdict)}</td>"
                f"<td>{'' if qt is None else f'{qt.q:.1f}'}</td></tr>"
            )
            rows.append((-1.0 if qt is None else qt.q, row))
        rows.sort(key=lambda r: r[0], reverse=True)  # Q_tech 높은 순, 점수 없는 것은 뒤
        head = "<tr><th>파일</th><th>상태</th><th>사유</th><th>라벨</th><th>Gate 0</th>"
        body = "".join(r for _, r in rows)
        return _page("프로파일", f"<table>{head}<th>Q_tech</th></tr>{body}</table>", clip)

    def gate0(self, q: dict) -> bytes:
        clip = self._clip(q)
        profiles = pipeline.list_profiles(self.store)
        judg = pipeline.gate0_judgments(self.store, profiles)
        items = []
        for p in profiles:
            d = judg.get(p.profile_id)
            if d is None or d.verdict != "needs_review":
                continue
            m = d.measurement
            src = _with_di("/audio/" + p.profile_id, clip)
            items.append(
                f'<li><span class="desc">{_e(p.path.name)}{_gear(p.metadata)} 라벨 {_e(p.label)}'
                f" · 기울기 {m.slope_db_per_oct:.1f} dB/oct"
                f" · 켑스트럼 {m.cep_peak_db:.1f} dB</span> {_audio(src)}"
                '<form method="post" action="/gate0/decide">'
                f'<input type="hidden" name="profile_id" value="{p.profile_id}">{_hidden_di(clip)}'
                '<button name="decision" value="pass">앰프 전용(pass)</button>'
                '<button name="decision" value="cab">캐비넷 포함(cab)</button></form></li>'
            )
        body = (
            f"{_picker(self.store, clip, {})}{_ref_section(self.store, clip)}"
            f'{REVIEW_HELP}<ul class="rows">{"".join(items)}</ul>'
        )
        return _page("Gate 0 확인 필요", body, clip)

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
        lb = recommend.load_library(self.store, self.w)
        profiles = pipeline.list_profiles(self.store)
        meta = {p.profile_id: p.metadata for p in profiles}
        defects = pipeline.qtech_defects(self.store, profiles)
        items = archetypes.load(self.store)
        pos = {pid: i for i, pid in enumerate(lb.ids)}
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

        def row(pid: str, text: str, pick: str, why: str = "") -> str:
            """후보 한 줄. `text`·`pick`(아키타입을 정하는 칸이나 상태 글)은 이미 HTML이다."""
            note = f"Q_tech {lb.q[pos[pid]]:.1f}" if pid in pos else _e(_defect_note(defects[pid]))
            reason = f' <small class="why">{_e(why)}</small>' if why else ""
            return (
                f'<li><span class="desc">{text}{_gear(meta[pid])} {note}{reason}'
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
                        f"{'순위 없음' if r.rank is None else r.rank}. {r.label} — {r.tier}"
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
                f"순서는 등급({' > '.join(ranking.TIERS)})이 먼저, 그다음 점수다.",
                f"점수는 {' · '.join(out.terms)}의 후보 내 백분위 평균이다. 귀로 확인하지 않았다."
                if out.terms
                else "이 아키타입은 소리 점수가 없다.",
                f"골든의 순위: {', '.join(ranks)}" if ranks else "",
                f"서열에 없는 골든 {unlisted}개(이 아키타입의 태그가 없다)." if unlisted else "",
                f"라이브러리에서 빠진 태그 {out.stale}개는 건너뛰었다." if out.stale else "",
            ]
            section = (
                f"<h2>{_e(name)} 후보 ({len(out.rows)})</h2>"
                + "".join(f'<p class="note">{_e(n)}</p>' for n in notes if n)
                + f'<ul class="rows">{rows}</ul>'
            )
        else:
            opts = "".join(f"<option>{_e(a.name)}</option>" for a in items)
            select = f'<select name="archetype">{opts}</select>'
            cands = "".join(row(pid, _e(pid[:12]), form(pid, select)) for pid in lb.ids)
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
            tabs.append(tab("/archetypes?all=1", f"전체 ({len(lb.ids)})", not on_tab))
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
                    f'<p class="note">태그가 붙은 캡처 {ignored}개가 모두 라이브러리 밖이라 '
                    "건너뛰었다.</p>"
                    if ignored
                    else ""
                )
            )
        keep = {"all": "1"} if show_all else {"archetype": name} if name else {}
        return _page("추천·골든", f"{_picker(self.store, clip, keep)}{head}{section}", clip)

    def golden(self, form: dict) -> bytes:
        clip = self._clip(form)  # 저장하기 전에 확인한다
        name = _one(form, "archetype")
        archetypes.set_golden(self.store, name, _one(form, "profile_id"))
        tab = "all=1" if "all" in form else f"archetype={quote(name, safe='')}"
        back = _with_di(f"/archetypes?{tab}", clip)
        return _page("골든 지정됨", f'<a href="{_e(back)}">돌아가기</a>', clip)

    def recommend_page(self, q: dict) -> bytes:
        name, clip = _one(q, "archetype"), self._clip(q)
        try:
            out = recommend.recommend(self.store, name, self.w)
        except recommend.GoldenRequired as e:
            raise HttpError(HTTPStatus.CONFLICT, f"{e} — /archetypes에서 골든을 지정할 것") from e
        meta = {p.profile_id: p.metadata for p in pipeline.list_profiles(self.store)}
        parts = [
            _picker(self.store, clip, {"archetype": name}),
            f"<p>기준 골든(목록에서 제외): {len(out['reference_goldens'])}개</p>",
        ]
        for method, res in out["methods"].items():
            v = res["verification"]
            rows = "".join(
                f'<tr data-method="{method}" data-rank="{r.rank}" data-profile="{r.profile_id}">'
                f"<td>{r.rank}</td><td>{_e(r.profile_id[:12])}{_gear(meta[r.profile_id])}</td>"
                f"<td>{r.distance:.3f}</td>"
                f"<td>{_breakdown(r.distance_breakdown)}</td>"
                f"<td>{r.q_tech:.1f} ({r.q_tech_percentile:.0f}%)</td>"
                f"<td>{_e(', '.join(f'{b.freq_hz:.0f}Hz Q{b.q:.1f} {b.gain_db:+.1f}dB' for b in r.delta_eq))}</td>"  # noqa: E501
                f"<td>{_audio(_with_di('/audio/' + r.profile_id, clip))}</td></tr>"
                for r in res["top5"]
            )
            parts.append(
                f"<h2>{_e(method)} — {_e(v.status.value)}: {_e(v.detail)}</h2><table><tr>"
                "<th>순위</th><th>프로파일</th><th>거리</th><th>분해</th><th>Q_tech(백분위)</th>"
                f"<th>ΔEQ</th><th>재생</th></tr>{rows}</table>"
            )
        return _page(f"추천: {name}", "".join(parts), clip)

    # ---- 블라인드 ----

    def blind(self, q: dict) -> bytes:
        method, clip = _one(q, "method"), self._clip(q)
        verify.load_blind(self.store, method)  # 시행이 없으면 여기서 에러
        done = verify.blind_answers(self.store, method)
        if len(done) == listening.N_TRIALS:
            return _page(f"블라인드 {method}", "<p>10회 완료 — 채점 기록됨</p>", clip)
        i = len(done)
        src = f"/blind-audio?method={method}&trial={i}&option="
        opts = "".join(
            f'<li><label class="desc"><input type="radio" name="choice" value="{k}" required>'
            f" 보기 {'ABC'[k]}"
            f"</label> {_audio(_with_di(f'{src}{k}', clip))}</li>"
            for k in range(3)
        )
        body = (
            f"{_picker(self.store, clip, {'method': method})}"
            f"<p>시행 {i + 1}/{listening.N_TRIALS}. 기준 X를 듣고 가장 닮은 보기를 고른다.</p>"
            f"<p>X {_audio(_with_di(src + 'golden', clip))}</p>"
            f'<form method="post" action="/blind"><input type="hidden" name="method" '
            f'value="{_e(method)}"><input type="hidden" name="trial" value="{i}">{_hidden_di(clip)}'
            f'<ol class="rows">{opts}</ol><button>제출</button></form>'
        )
        return _page(f"블라인드 {method}", body, clip)

    def blind_post(self, form: dict) -> bytes:
        method, clip = _one(form, "method"), self._clip(form)
        g = verify.blind_answer(self.store, method, _int(form, "trial"), _int(form, "choice"), clip)
        if g is not None:
            body = f"<p>{g.n_correct}/{listening.N_TRIALS} — 통과 {g.passed}</p>"
            return _page("채점", body, clip)
        nxt = _with_di(f"/blind?method={quote(method, safe='')}", clip)
        return _page("저장", f'<a href="{_e(nxt)}">다음 시행</a>', clip)

    # ---- 오디오 ----

    def _wav(self, pid: str, clip: str | None) -> bytes:
        by_id = {p.profile_id: p for p in pipeline.list_profiles(self.store)}
        if pid not in by_id:
            raise HttpError(HTTPStatus.NOT_FOUND, f"없는 프로파일: {pid}")
        rec = render.render(by_id[pid].path, 1.0, self.store, profile_id=pid, clip=clip)
        data = rec.path.read_bytes()  # 보낼 수 있는 소리만 재생 기록에 남긴다
        listening.append_listening(
            self.store,
            "play",
            {"profile_id": pid, "ir_sha256": rec.ir_sha256, "di_sha256": rec.di_sha256},
        )
        return data

    def audio(self, pid: str, q: dict) -> bytes:
        return self._wav(pid, self._clip(q))

    def blind_audio(self, q: dict) -> bytes:
        ts = verify.load_blind(self.store, _one(q, "method"))
        clip = self._clip(q)
        # 시행 생성 뒤 IR이나 기록된 클립의 내용이 바뀌었으면 재생하지 않는다(기록 = 들은 것)
        verify.require_trial_inputs(self.store, ts, clip)
        t = _pick(ts.trials, _int(q, "trial"))
        if _one(q, "option") == "golden":
            return self._wav(t.golden, clip)
        return self._wav(_pick(t.options, _int(q, "option")), clip)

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
        rec = render.render(path, 1.0, self.store, clip=clip, extra_ir=extra)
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
    if not v.isdigit():
        raise HttpError(HTTPStatus.BAD_REQUEST, f"{key}는 0 이상 정수: {v!r}")
    return int(v)


def _pick(seq, i: int):
    if i >= len(seq):
        raise HttpError(HTTPStatus.BAD_REQUEST, f"범위 밖 인덱스 {i} (0~{len(seq) - 1})")
    return seq[i]


def _breakdown(br: dict[str, float]) -> str:
    return _e(" ".join(f"{k}={v:.2f}" for k, v in br.items()))


def make_server(store: Store, band_weights: np.ndarray, port: int = 8765) -> ThreadingHTTPServer:
    app = App(store, band_weights)
    gets: dict[str, Callable[[dict], bytes]] = {
        "/guide": app.guide,
        "/": app.index,
        "/gate0": app.gate0,
        "/archetypes": app.archetypes_page,
        "/recommend": app.recommend_page,
        "/blind": app.blind,
        "/blind-audio": app.blind_audio,
        "/gate0-ref-audio": app.gate0_ref_audio,
    }
    posts: dict[str, Callable[[dict], bytes]] = {
        "/gate0/decide": app.gate0_decide,
        "/golden": app.golden,
        "/blind": app.blind_post,
    }

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, ctype: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _dispatch(self, fn: Callable[[], bytes], ctype: str) -> None:
            try:
                self._send(200, ctype, fn())
            except HttpError as e:
                self._send(e.status, "text/plain; charset=utf-8", str(e).encode())
            except (ValueError, OSError) as e:
                # 설정 누락(기준 IR·DI·시행 없음)·읽을 수 없는 파일은 409, 입력 오류도 사유를 남긴다
                self._send(409, "text/plain; charset=utf-8", str(e).encode())

        def _trusted(self) -> bool:
            """DNS rebinding(Host)과 다른 사이트의 폼 제출(Origin)을 막는다."""
            own = f"{HOST}:{self.server.server_address[1]}"
            origin = self.headers.get("Origin")
            return self.headers.get("Host") == own and origin in (None, f"http://{own}")

        def do_GET(self) -> None:
            if not self._trusted():
                return self._send(403, "text/plain; charset=utf-8", b"forbidden")
            u = urlsplit(self.path)
            q = parse_qs(u.query)
            if u.path.startswith("/audio/"):
                pid = u.path.removeprefix("/audio/")
                self._dispatch(lambda: app.audio(pid, q), "audio/wav")
            elif u.path in ("/blind-audio", "/gate0-ref-audio"):
                self._dispatch(lambda: gets[u.path](q), "audio/wav")
            elif u.path in gets:
                self._dispatch(lambda: gets[u.path](q), "text/html; charset=utf-8")
            else:
                self._send(404, "text/plain; charset=utf-8", b"not found")

        def do_POST(self) -> None:
            if not self._trusted():
                return self._send(403, "text/plain; charset=utf-8", b"forbidden")
            u = urlsplit(self.path)
            if u.path in posts:
                self._dispatch(lambda: posts[u.path](self._form()), "text/html; charset=utf-8")
            else:
                self._send(404, "text/plain; charset=utf-8", b"not found")

        def _form(self) -> dict:
            length = self.headers.get("Content-Length", "0")
            if not length.isdigit():
                raise HttpError(HTTPStatus.BAD_REQUEST, f"Content-Length는 0 이상 정수: {length!r}")
            return parse_qs(self.rfile.read(int(length)).decode())

        def log_message(self, *args) -> None:
            pass

    return ThreadingHTTPServer((HOST, port), Handler)
