"""로컬 HTML 화면(계획 3.9). 표준 라이브러리 `http.server`, 127.0.0.1에만 바인드한다.

페이지: 순위표(/), Gate 0 확인(/gate0), 골든 지정(/archetypes), 추천(/recommend),
블라인드 시행(/blind), Q_tech 청취 순위(/qtech). 모든 재생은 `render.render`를 거치고
청취 기록에 기준 IR sha256이 남는다. 기준 IR·DI가 없으면 재생은 409 에러다.
"""

import html
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

import numpy as np

from nam_map import archetypes, listening, pipeline, recommend, render, verify
from nam_map.store import Store

HOST = "127.0.0.1"
NAV = ("/", "/gate0", "/archetypes", "/blind?method=baseline", "/blind?method=high_dim", "/qtech")


class HttpError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


def _e(x: object) -> str:
    return html.escape(str(x))


def _page(title: str, body: str) -> bytes:
    nav = " · ".join(f'<a href="{_e(u)}">{_e(u)}</a>' for u in NAV)
    return (
        f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>{_e(title)}</title>'
        "<style>body{font-family:sans-serif;margin:16px}td,th{border:1px solid #ccc;"
        "padding:2px 6px}table{border-collapse:collapse}</style></head>"
        f"<body><nav>{nav}</nav><h1>{_e(title)}</h1>{body}</body></html>"
    ).encode()


def _audio(src: str) -> str:
    return f'<audio controls preload="none" src="{_e(src)}"></audio>'


class App:
    def __init__(self, store: Store, band_weights: np.ndarray) -> None:
        self.store = store
        self.w = np.asarray(band_weights)

    # ---- 페이지 ----

    def index(self, q: dict) -> bytes:
        profiles = pipeline.list_profiles(self.store)
        judg = pipeline.gate0_judgments(self.store, profiles)
        scores = pipeline.qtech_scores(self.store, profiles)
        rows = []
        for p in profiles:
            verdict = judg[p.profile_id].verdict if p.profile_id in judg else ""
            status = "needs_review" if verdict == "needs_review" else p.admission.status.value
            qt = scores.get(p.profile_id, {}).get(pipeline.RANK_MV)
            row = (
                f'<tr data-status="{status}"><td>{_e(p.path.parent.name)}/{_e(p.path.name)}</td>'
                f"<td>{_e(status)}</td><td>{_e(p.admission.reason or '')}</td>"
                f"<td>{_e(p.label or '')}</td><td>{_e(verdict)}</td>"
                f"<td>{'' if qt is None else f'{qt.q:.1f}'}</td></tr>"
            )
            rows.append((-1.0 if qt is None else qt.q, row))
        rows.sort(key=lambda r: r[0], reverse=True)  # Q_tech 높은 순, 점수 없는 것은 뒤
        head = "<tr><th>파일</th><th>상태</th><th>사유</th><th>라벨</th><th>Gate 0</th>"
        body = "".join(r for _, r in rows)
        return _page("프로파일", f"<table>{head}<th>Q_tech</th></tr>{body}</table>")

    def gate0(self, q: dict) -> bytes:
        profiles = pipeline.list_profiles(self.store)
        judg = pipeline.gate0_judgments(self.store, profiles)
        items = []
        for p in profiles:
            d = judg.get(p.profile_id)
            if d is None or d.verdict != "needs_review":
                continue
            m = d.measurement
            items.append(
                f"<li>{_e(p.path.name)} 라벨 {_e(p.label)} · 기울기 {m.slope_db_per_oct:.1f} dB/oct"
                f" · 켑스트럼 {m.cep_peak_db:.1f} dB {_audio('/audio/' + p.profile_id)}"
                '<form method="post" action="/gate0/decide">'
                f'<input type="hidden" name="profile_id" value="{p.profile_id}">'
                '<button name="decision" value="pass">앰프 전용(pass)</button>'
                '<button name="decision" value="cab">캐비넷 포함(cab)</button></form></li>'
            )
        return _page("Gate 0 확인 필요", f"<ul>{''.join(items)}</ul>")

    def gate0_decide(self, form: dict) -> bytes:
        decision = _one(form, "decision")
        if decision not in ("pass", "cab"):
            raise HttpError(HTTPStatus.BAD_REQUEST, f"결정은 pass|cab: {decision!r}")
        _, ir_sha = render.reference_ir(self.store)
        pipeline.decide_gate0(self.store, _one(form, "profile_id"), decision, ir_sha)
        return _page("결정 저장", '<a href="/gate0">돌아가기</a>')

    def archetypes_page(self, q: dict) -> bytes:
        lb = recommend.load_library(self.store, self.w)
        opts = "".join(f"<option>{_e(a.name)}</option>" for a in archetypes.load(self.store))
        arch = "".join(
            f'<li><a href="/recommend?archetype={_e(quote(a.name, safe=""))}">{_e(a.name)}</a> — '
            f"{_e(a.description)} (골든 {len(a.goldens)})</li>"
            for a in archetypes.load(self.store)
        )
        cands = "".join(
            f"<li>{_e(pid[:12])} Q_tech {lb.q[i]:.1f} {_audio('/audio/' + pid)}"
            '<form method="post" action="/golden">'
            f'<input type="hidden" name="profile_id" value="{pid}">'
            f'<select name="archetype">{opts}</select><button>골든 지정</button></form></li>'
            for i, pid in enumerate(lb.ids)
        )
        return _page("아키타입·골든", f"<ul>{arch}</ul><h2>후보</h2><ul>{cands}</ul>")

    def golden(self, form: dict) -> bytes:
        archetypes.set_golden(self.store, _one(form, "archetype"), _one(form, "profile_id"))
        return _page("골든 지정됨", '<a href="/archetypes">돌아가기</a>')

    def recommend_page(self, q: dict) -> bytes:
        name = _one(q, "archetype")
        try:
            out = recommend.recommend(self.store, name, self.w)
        except recommend.GoldenRequired as e:
            raise HttpError(HTTPStatus.CONFLICT, f"{e} — /archetypes에서 골든을 지정할 것") from e
        parts = [f"<p>기준 골든(목록에서 제외): {len(out['reference_goldens'])}개</p>"]
        for method, res in out["methods"].items():
            v = res["verification"]
            rows = "".join(
                f'<tr data-method="{method}" data-rank="{r.rank}" data-profile="{r.profile_id}">'
                f"<td>{r.rank}</td><td>{_e(r.profile_id[:12])}</td><td>{r.distance:.3f}</td>"
                f"<td>{_breakdown(r.distance_breakdown)}</td>"
                f"<td>{r.q_tech:.1f} ({r.q_tech_percentile:.0f}%)</td>"
                f"<td>{_e(', '.join(f'{b.freq_hz:.0f}Hz Q{b.q:.1f} {b.gain_db:+.1f}dB' for b in r.delta_eq))}</td>"  # noqa: E501
                f"<td>{_audio('/audio/' + r.profile_id)}</td></tr>"
                for r in res["top5"]
            )
            parts.append(
                f"<h2>{_e(method)} — {_e(v.status.value)}: {_e(v.detail)}</h2><table><tr>"
                "<th>순위</th><th>프로파일</th><th>거리</th><th>분해</th><th>Q_tech(백분위)</th>"
                f"<th>ΔEQ</th><th>재생</th></tr>{rows}</table>"
            )
        return _page(f"추천: {name}", "".join(parts))

    # ---- 블라인드 ----

    def blind(self, q: dict) -> bytes:
        method = _one(q, "method")
        verify.load_blind(self.store, method)  # 시행이 없으면 여기서 에러
        done = verify.blind_answers(self.store, method)
        if len(done) == listening.N_TRIALS:
            return _page(f"블라인드 {method}", "<p>10회 완료 — 채점 기록됨</p>")
        i = len(done)
        opts = "".join(
            f'<li><label><input type="radio" name="choice" value="{k}" required> 보기 {"ABC"[k]}'
            f"</label> {_audio(f'/blind-audio?method={method}&trial={i}&option={k}')}</li>"
            for k in range(3)
        )
        body = (
            f"<p>시행 {i + 1}/{listening.N_TRIALS}. 기준 X를 듣고 가장 닮은 보기를 고른다.</p>"
            f"<p>X {_audio(f'/blind-audio?method={method}&trial={i}&option=golden')}</p>"
            f'<form method="post" action="/blind"><input type="hidden" name="method" '
            f'value="{_e(method)}"><input type="hidden" name="trial" value="{i}">'
            f"<ol>{opts}</ol><button>제출</button></form>"
        )
        return _page(f"블라인드 {method}", body)

    def blind_post(self, form: dict) -> bytes:
        method = _one(form, "method")
        g = verify.blind_answer(self.store, method, _int(form, "trial"), _int(form, "choice"))
        if g is not None:
            return _page("채점", f"<p>{g.n_correct}/{listening.N_TRIALS} — 통과 {g.passed}</p>")
        return _page("저장", f'<a href="/blind?method={_e(method)}">다음 시행</a>')

    # ---- Q_tech 청취 ----

    def qtech(self, q: dict) -> bytes:
        sample = verify.load_qtech_sample(self.store)
        items = "".join(
            f"<li>보기 {k + 1} {_audio(f'/qtech-audio?index={k}')} 순위 "
            f'<input type="number" name="rank" min="1" max="{len(sample)}" required></li>'
            for k in range(len(sample))
        )
        body = (
            "<p>기술적 품질이 좋은 순서로 1부터 순위를 매긴다(1 = 최고).</p>"
            f'<form method="post" action="/qtech"><ol>{items}</ol><button>제출</button></form>'
        )
        return _page("Q_tech 청취 순위", body)

    def qtech_post(self, form: dict) -> bytes:
        rho = verify.qtech_spearman(self.store, [int(r) for r in form.get("rank", [])])
        return _page("Spearman", f"<p>ρ = {rho:.3f}</p>")

    # ---- 오디오 ----

    def _wav(self, pid: str) -> bytes:
        by_id = {p.profile_id: p for p in pipeline.list_profiles(self.store)}
        if pid not in by_id:
            raise HttpError(HTTPStatus.NOT_FOUND, f"없는 프로파일: {pid}")
        rec = render.render(by_id[pid].path, 1.0, self.store, profile_id=pid)
        listening.append_listening(
            self.store, "play", {"profile_id": pid, "ir_sha256": rec.ir_sha256}
        )
        return rec.path.read_bytes()

    def blind_audio(self, q: dict) -> bytes:
        ts = verify.load_blind(self.store, _one(q, "method"))
        # 시행 생성 뒤 IR·DI가 바뀌면 재생하지 않는다(기록된 IR = 들은 IR)
        verify.require_trial_inputs(self.store, ts)
        t = _pick(ts.trials, _int(q, "trial"))
        if _one(q, "option") == "golden":
            return self._wav(t.golden)
        return self._wav(_pick(t.options, _int(q, "option")))

    def qtech_audio(self, q: dict) -> bytes:
        verify.require_qtech_sample_input(self.store)
        return self._wav(_pick(verify.load_qtech_sample(self.store), _int(q, "index")))


def _one(d: dict, key: str) -> str:
    v = d.get(key)
    if not v:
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
        "/": app.index,
        "/gate0": app.gate0,
        "/archetypes": app.archetypes_page,
        "/recommend": app.recommend_page,
        "/blind": app.blind,
        "/qtech": app.qtech,
        "/blind-audio": app.blind_audio,
        "/qtech-audio": app.qtech_audio,
    }
    posts: dict[str, Callable[[dict], bytes]] = {
        "/gate0/decide": app.gate0_decide,
        "/golden": app.golden,
        "/blind": app.blind_post,
        "/qtech": app.qtech_post,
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
            except (ValueError, FileNotFoundError) as e:
                # 설정 누락(기준 IR·DI·시행 없음)은 409, 입력 오류도 본문에 사유를 남긴다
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
                self._dispatch(lambda: app._wav(pid), "audio/wav")
            elif u.path in ("/blind-audio", "/qtech-audio"):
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
