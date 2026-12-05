"""TONE3000 클라이언트 테스트. 네트워크 없이 httpx.MockTransport만 쓴다."""

import base64
import errno
import hashlib
import http.client
import json
import re
import socket
import stat
import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from pydantic import ValidationError

from nam_map import t3k

API = t3k.API_BASE
API_HOST_RE = re.escape(t3k.API_HOST)


class FakeClock:
    """가짜 시계. sleep이 시계를 앞으로 민다."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


Handler = Callable[[httpx.Request], httpx.Response]


class Recorder:
    """트랜스포트가 받은 요청과 그 시각을 기록한다."""

    def __init__(self, handler: Handler, clock: FakeClock) -> None:
        self.handler = handler
        self.clock = clock
        self.requests: list[httpx.Request] = []
        self.times: list[float] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.times.append(self.clock.now)
        return self.handler(request)

    @property
    def paths(self) -> list[str]:
        return [r.url.path for r in self.requests]


def token_response(n: int) -> dict[str, object]:
    return {
        "access_token": f"access-{n}",
        "refresh_token": f"refresh-{n}",
        "expires_in": 3600,
        "token_type": "Bearer",
    }


@pytest.fixture
def token_path(tmp_path: Path) -> Path:
    path = tmp_path / "secrets" / "t3k_token.json"
    t3k.save_token(t3k.Token.model_validate(token_response(0)), path)
    return path


def make_client(
    handler: Handler, token_path: Path, clock: FakeClock
) -> tuple[t3k.T3kClient, Recorder]:
    recorder = Recorder(handler, clock)
    client = t3k.T3kClient(
        http=httpx.Client(transport=httpx.MockTransport(recorder)),
        client_id="cid",
        token_path=token_path,
        limiter=t3k.RateLimiter(clock=clock.time, sleep=clock.sleep),
        sleep=clock.sleep,
    )
    return client, recorder


# ---------- PKCE · OAuth ----------


def test_pkce_pair_is_s256() -> None:
    verifier, challenge = t3k.make_pkce_pair()
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert 43 <= len(verifier) <= 128
    assert re.fullmatch(r"[A-Za-z0-9\-._~]+", verifier) is not None
    assert challenge == expected.decode()
    assert t3k.make_pkce_pair()[0] != verifier


def test_authorization_url_has_exact_pkce_params() -> None:
    url = t3k.authorization_url("cid", "http://127.0.0.1:8976/callback", "chal", "st")
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == t3k.AUTHORIZE_URL
    assert parse_qs(parts.query) == {
        "response_type": ["code"],
        "client_id": ["cid"],
        "redirect_uri": ["http://127.0.0.1:8976/callback"],
        "code_challenge": ["chal"],
        "code_challenge_method": ["S256"],
        "state": ["st"],
    }


def test_exchange_code_posts_verifier_and_saves_token_0600(tmp_path: Path) -> None:
    clock = FakeClock()
    recorder = Recorder(lambda r: httpx.Response(200, json=token_response(1)), clock)
    http = httpx.Client(transport=httpx.MockTransport(recorder))
    path = tmp_path / "secrets" / "t3k_token.json"

    token = t3k.exchange_code(
        http, "cid", "the-code", "the-verifier", "http://127.0.0.1:1/cb", path
    )

    assert str(recorder.requests[0].url) == t3k.TOKEN_URL
    assert parse_qs(recorder.requests[0].content.decode()) == {
        "grant_type": ["authorization_code"],
        "code": ["the-code"],
        "code_verifier": ["the-verifier"],
        "redirect_uri": ["http://127.0.0.1:1/cb"],
        "client_id": ["cid"],
    }
    assert token == t3k.Token.model_validate(token_response(1))
    assert json.loads(path.read_text()) == token_response(1)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _browser(
    *replies: dict[str, str | None],
) -> tuple[Callable[[str], None], list[dict[str, list[str]]], list[int]]:
    """가짜 브라우저: 인가 주소를 받으면 그 redirect_uri로 `replies`를 차례로 보낸다.

    쿼리 = 받은 state + reply(reply 값이 덮고, 값이 None인 키는 뺀다). 콜백 응답의 상태를 모은다.
    """
    seen: list[dict[str, list[str]]] = []
    statuses: list[int] = []

    def open_browser(url: str) -> None:
        q = parse_qs(urlsplit(url).query)
        seen.append(q)
        cb = urlsplit(q["redirect_uri"][0])
        queries = [{"state": q["state"][0], **reply} for reply in replies]
        paths = [
            f"{cb.path}?{urlencode({k: v for k, v in x.items() if v is not None})}" for x in queries
        ]

        def visit() -> None:
            for path in paths:
                conn = http.client.HTTPConnection(cb.hostname, cb.port)
                conn.request("GET", path)
                statuses.append(conn.getresponse().status)
                conn.close()

        threading.Thread(target=visit, daemon=True).start()

    return open_browser, seen, statuses


def _within(fn: Callable[[], t3k.Token], seconds: float = 10.0) -> t3k.Token:
    """`login`의 기본 시간 제한은 사람 기준이라 길다 — 테스트가 멈추지 않고 실패하게 따로 돌린다."""
    out: dict[str, object] = {}

    def run() -> None:
        try:
            out["value"] = fn()
        except Exception as e:
            out["error"] = e

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        pytest.fail(f"login이 {seconds}s 안에 끝나지 않았다")
    if "error" in out:
        raise out["error"]  # type: ignore[misc]
    return out["value"]  # type: ignore[return-value]


def test_login_trades_the_callback_code_for_a_saved_token(tmp_path: Path) -> None:
    recorder = Recorder(lambda r: httpx.Response(200, json=token_response(1)), FakeClock())
    http = httpx.Client(transport=httpx.MockTransport(recorder))
    port, path = _free_port(), tmp_path / "secrets" / "t3k_token.json"
    browser, seen, _ = _browser({"code": "the-code"})

    token = _within(lambda: t3k.login(http, "cid", path, port=port, open_browser=browser))

    (auth,) = seen
    redirect = f"http://127.0.0.1:{port}/callback"
    form = parse_qs(recorder.requests[0].content.decode())
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(form["code_verifier"][0].encode()).digest()
    ).rstrip(b"=")
    assert (auth["client_id"], auth["redirect_uri"]) == (["cid"], [redirect])
    assert auth["code_challenge"] == [challenge.decode()]  # 보낸 challenge의 verifier로 교환한다
    assert {k: form[k] for k in ("code", "redirect_uri", "client_id")} == {
        "code": ["the-code"],
        "redirect_uri": [redirect],
        "client_id": ["cid"],
    }
    assert token == t3k.Token.model_validate(token_response(1))
    assert json.loads(path.read_text()) == token_response(1)


def test_login_prints_the_authorization_url_for_when_no_browser_opens(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recorder = Recorder(lambda r: httpx.Response(200, json=token_response(1)), FakeClock())
    http = httpx.Client(transport=httpx.MockTransport(recorder))
    path = tmp_path / "secrets" / "t3k_token.json"
    user, _, _ = _browser({"code": "the-code"})

    def no_browser(url: str) -> bool:
        # WSL처럼 열 브라우저가 없다. 사용자는 터미널에 찍힌 주소(마지막 줄)를 복사해 연다
        user(capsys.readouterr().err.splitlines()[-1])
        return False  # webbrowser.open은 실패를 False로 알린다

    port = _free_port()
    token = _within(lambda: t3k.login(http, "cid", path, port=port, open_browser=no_browser))

    assert token == t3k.Token.model_validate(token_response(1))
    assert json.loads(path.read_text()) == token_response(1)


def test_login_prints_no_address_when_the_callback_port_is_taken(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recorder = Recorder(lambda r: httpx.Response(200, json=token_response(1)), FakeClock())
    http = httpx.Client(transport=httpx.MockTransport(recorder))
    opened: list[str] = []
    with socket.socket() as taken:  # 다른 프로세스가 콜백 포트를 듣고 있다
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        with pytest.raises(OSError, match="in use") as e:
            t3k.login(http, "cid", tmp_path / "t.json", port=port, open_browser=opened.append)
    # 찍힌 주소를 열면 콜백이 그 다른 프로세스로 간다 — 포트를 잡기 전에는 주소를 내보내지 않는다
    assert (e.value.errno, capsys.readouterr().err, opened) == (errno.EADDRINUSE, "", [])
    assert recorder.requests == []


def test_login_ignores_callbacks_without_its_state_and_keeps_waiting(tmp_path: Path) -> None:
    recorder = Recorder(lambda r: httpx.Response(200, json=token_response(1)), FakeClock())
    http = httpx.Client(transport=httpx.MockTransport(recorder))
    path = tmp_path / "secrets" / "t3k_token.json"
    browser, _, statuses = _browser(
        {"state": "forged", "code": "stolen"},
        {"state": None, "code": "stolen"},  # state 없는 콜백(로그인 CSRF)
        {"state": "forged", "error": "access_denied"},  # 남의 요청으로 대기를 끝내지 못한다
        {"code": "the-code"},
    )

    token = _within(lambda: t3k.login(http, "cid", path, port=_free_port(), open_browser=browser))

    assert statuses[:3] == [400, 400, 400]  # 마지막(진짜) 응답은 로그인이 끝난 뒤에 읽힐 수 있다
    assert [parse_qs(r.content.decode())["code"] for r in recorder.requests] == [["the-code"]]
    assert token == t3k.Token.model_validate(token_response(1))


@pytest.mark.parametrize(
    ("replies", "timeout_s", "message"),
    [
        ([{"error": "access_denied"}], 10.0, "인가 거부: access_denied"),
        ([], 0.2, "로그인 콜백을 0.2초 안에 받지 못했다"),  # 브라우저에서 돌아오지 않았다
    ],
    ids=["denied", "timed-out"],
)
def test_login_fails_on_a_denied_callback_or_after_the_time_limit(
    tmp_path: Path, replies, timeout_s, message
) -> None:
    recorder = Recorder(lambda r: httpx.Response(200, json=token_response(1)), FakeClock())
    http = httpx.Client(transport=httpx.MockTransport(recorder))
    path = tmp_path / "secrets" / "t3k_token.json"
    browser, _, _ = _browser(*replies)
    with pytest.raises(t3k.AuthError, match=message):
        _within(
            lambda: t3k.login(
                http, "cid", path, port=_free_port(), open_browser=browser, timeout_s=timeout_s
            )
        )
    assert (len(recorder.requests), path.exists()) == (0, False)  # 토큰 요청도, 파일도 없다


def test_exchange_code_error_status_raises(tmp_path: Path) -> None:
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400, json={})))
    with pytest.raises(t3k.AuthError):
        t3k.exchange_code(http, "cid", "c", "v", "http://127.0.0.1:1/cb", tmp_path / "t.json")


def test_401_refreshes_token_once_then_retries(token_path: Path) -> None:
    token_path.chmod(0o644)  # 덮어쓸 때도 600으로 되돌리는지 본다
    calls = {"search": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/oauth/token":
            return httpx.Response(200, json=token_response(1))
        calls["search"] += 1
        if calls["search"] == 1:
            return httpx.Response(401)
        return httpx.Response(200, json={"data": []})

    client, rec = make_client(handler, token_path, FakeClock())
    client.get(f"{API}{t3k.SEARCH_PATH}")

    assert rec.paths == [t3k.SEARCH_PATH, "/api/v1/oauth/token", t3k.SEARCH_PATH]
    assert parse_qs(rec.requests[1].content.decode()) == {
        "grant_type": ["refresh_token"],
        "refresh_token": ["refresh-0"],
        "client_id": ["cid"],
    }
    assert [r.headers["Authorization"] for r in (rec.requests[0], rec.requests[2])] == [
        "Bearer access-0",
        "Bearer access-1",
    ]
    assert json.loads(token_path.read_text()) == token_response(1)
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600


def test_second_401_after_refresh_raises_auth_error(token_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/oauth/token":
            return httpx.Response(200, json=token_response(1))
        return httpx.Response(401)

    client, rec = make_client(handler, token_path, FakeClock())
    with pytest.raises(t3k.AuthError):
        client.get(f"{API}{t3k.SEARCH_PATH}")
    assert rec.paths == [t3k.SEARCH_PATH, "/api/v1/oauth/token", t3k.SEARCH_PATH]


def test_missing_token_file_raises_before_any_request(tmp_path: Path) -> None:
    client, rec = make_client(lambda r: httpx.Response(200), tmp_path / "none.json", FakeClock())
    with pytest.raises(t3k.AuthError):
        client.get(f"{API}{t3k.SEARCH_PATH}")
    assert rec.requests == []


# ---------- 검색 · 후보 ----------


def search_handler(ids: list[int]) -> Handler:
    # 문서의 `PaginatedResponse<Tones[]>` 봉투. 클라이언트가 안 읽는 `total_pages`는 뺐다
    def handler(request: httpx.Request) -> httpx.Response:
        data = [{"id": i, "title": f"tone {i}", "gear": "amp"} for i in ids]
        return httpx.Response(
            200, json={"data": data, "page": 1, "page_size": len(ids), "total": len(ids)}
        )

    return handler


def test_search_sends_exact_params_and_returns_ids(token_path: Path) -> None:
    ids = list(range(500, 520))
    client, rec = make_client(search_handler(ids), token_path, FakeClock())

    result = t3k.search(client, "Twin Reverb", "amp")

    assert result == ids
    assert rec.paths == [t3k.SEARCH_PATH]
    assert dict(rec.requests[0].url.params) == {
        "query": "Twin Reverb",
        "gears": "amp",
        "sort": "downloads-all-time",
        "page_size": str(t3k.MAX_CANDIDATES),
    }


@pytest.mark.parametrize("page_size", [0, t3k.MAX_PAGE_SIZE + 1])
def test_search_rejects_out_of_range_page_size(token_path: Path, page_size: int) -> None:
    client, rec = make_client(search_handler([1]), token_path, FakeClock())
    with pytest.raises(ValueError, match=f"page_size는 1~{t3k.MAX_PAGE_SIZE}"):
        t3k.search(client, "x", "amp", page_size=page_size)
    assert rec.requests == []


def test_search_accepts_max_page_size_and_amp_cab(token_path: Path) -> None:
    client, rec = make_client(search_handler([7]), token_path, FakeClock())
    assert t3k.search(client, "x", "amp-cab", page_size=t3k.MAX_PAGE_SIZE) == [7]
    assert rec.requests[0].url.params["page_size"] == str(t3k.MAX_PAGE_SIZE)
    assert rec.requests[0].url.params["gears"] == "amp-cab"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"<html>not json"),
        httpx.Response(200, json={"items": []}),
        httpx.Response(200, json={"data": [{"title": "no id"}]}),
    ],
)
def test_search_malformed_response_raises(token_path: Path, response: httpx.Response) -> None:
    client, _ = make_client(lambda r: response, token_path, FakeClock())
    with pytest.raises(t3k.ResponseError):
        t3k.search(client, "x", "amp")


@pytest.mark.parametrize("source", ["search", "user"])
@pytest.mark.parametrize("n", [1, 20, 21])
def test_make_candidates_truncates_to_max(source: str, n: int) -> None:
    ids = list(range(1000, 1000 + n))
    cand = t3k.make_candidates("clean", ids, source)
    assert (t3k.MAX_CANDIDATES, t3k.MAX_PAGE_SIZE) == (20, 25)
    assert cand.tone_ids == ids[: t3k.MAX_CANDIDATES]
    assert len(cand.tone_ids) == min(n, 20)
    assert cand.source == source


def test_search_21_results_become_exactly_20_candidates(token_path: Path) -> None:
    ids = list(range(700, 721))
    client, _ = make_client(search_handler(ids), token_path, FakeClock())
    cand = t3k.make_candidates("clean", t3k.search(client, "x", "amp"), "search")
    assert len(cand.tone_ids) == 20
    assert cand.tone_ids == ids[:20]


def test_search_rejects_unknown_gear(token_path: Path) -> None:
    client, rec = make_client(search_handler([1]), token_path, FakeClock())
    with pytest.raises(ValueError, match="gear는"):
        t3k.search(client, "x", "pedal")  # type: ignore[arg-type]
    assert rec.requests == []


def test_refresh_failure_raises_auth_error(token_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/oauth/token":
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(401)

    client, rec = make_client(handler, token_path, FakeClock())
    with pytest.raises(t3k.AuthError):
        client.get(f"{API}{t3k.SEARCH_PATH}")
    assert rec.paths == [t3k.SEARCH_PATH, "/api/v1/oauth/token"]
    assert json.loads(token_path.read_text()) == token_response(0)


def test_make_candidates_empty_raises() -> None:
    with pytest.raises(ValidationError) as e:
        t3k.make_candidates("clean", [], "user")
    assert [(x["loc"], x["type"]) for x in e.value.errors()] == [(("tone_ids",), "too_short")]


def test_candidates_file_over_max_rejected() -> None:
    raw = {"archetype": "a", "source": "user", "tone_ids": list(range(t3k.MAX_CANDIDATES + 1))}
    with pytest.raises(ValidationError) as e:
        t3k.Candidates.model_validate(raw)
    assert [(x["loc"], x["type"]) for x in e.value.errors()] == [(("tone_ids",), "too_long")]


# ---------- 요청률 ----------


def test_rate_limiter_caps_any_60s_window_at_90_counting_retries_and_refreshes(
    token_path: Path,
) -> None:
    statuses: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        n = len(statuses) + 1
        if request.url.path == "/api/v1/oauth/token":
            resp = httpx.Response(200, json=token_response(n))
        elif n % 11 == 0:
            resp = httpx.Response(401)
        elif n % 7 == 0:
            resp = httpx.Response(429, headers={"Retry-After": "0"})
        else:
            resp = httpx.Response(200, json={"data": []})
        statuses.append(resp.status_code)
        return resp

    clock = FakeClock()
    client, rec = make_client(handler, token_path, clock)
    while len(rec.requests) < 300:
        client.get(f"{API}{t3k.SEARCH_PATH}")

    times = rec.times
    max_in_window = max(sum(1 for u in times if t <= u < t + 60.0) for t in times)
    assert t3k.RATE_LIMIT_MAX == 90
    assert max_in_window == t3k.RATE_LIMIT_MAX
    # 갱신과 429 재시도도 기록된 요청(=제한기 통과분)에 들어 있다
    assert rec.paths.count("/api/v1/oauth/token") == statuses.count(401)
    assert clock.sleeps.count(0.0) == statuses.count(429)
    assert len(rec.requests) == len(statuses)


# ---------- 승인 · 다운로드 ----------


FILES_HOST = "files.tone3000.com"


def dl_path(model_id: int) -> str:
    return f"/api/v1/models/{model_id}/download/model.nam"


def model_url(model_id: int) -> str:
    # 실계정 관측(2026-11-29): model_url은 API 호스트의 다운로드 경로이고 쿼리가 없다
    return f"{API}{dl_path(model_id)}"


def file_url(model_id: int) -> str:
    # 실계정 관측: 다운로드 경로는 본문 없는 302로 파일 호스트의 서명 주소(`verify=`)를 준다
    return f"https://{FILES_HOST}/f{model_id}.nam?verify=sig{model_id}"


def models_page(tone_id: int, model_urls: dict[int, str], total_pages: int = 1) -> dict:
    """문서의 `PaginatedResponse<Model[]>` (List Models)."""
    data = [
        {"id": m, "model_url": url, "name": f"model {m}", "tone_id": tone_id}
        for m, url in model_urls.items()
    ]
    return {
        "data": data,
        "page": 1,
        "page_size": t3k.MODELS_PAGE_SIZE,
        "total": len(data),
        "total_pages": total_pages,
    }


LICENSES = ("t3k", "cc-by", "cc-by-nc")  # 문서의 License 값 — 톤마다 다르게 준다


class FakeApi:
    """톤 메타·모델 목록·모델 파일을 흉내 낸다. overrides의 경로는 큐에 든 응답을 먼저 돌려준다.

    모델 목록은 모든 톤이 같은 경로를 쓰므로 `models_overrides`(tone_id → 큐)로 따로 가로챈다.
    """

    def __init__(self, tones: dict[int, list[int]]) -> None:
        self.tones = tones
        self.overrides: dict[str, list[httpx.Response]] = {}
        self.models_overrides: dict[int, list[httpx.Response]] = {}

    def meta(self, tone_id: int) -> dict[str, object]:
        # 문서의 Tone: 모델 목록이 없다(`models` 키 없음). `url`은 톤 페이지 주소다
        return {
            "id": tone_id,
            "title": f"tone {tone_id}",
            "gear": "amp",
            "license": LICENSES[tone_id % len(LICENSES)],
            "url": f"{API}/tones/{tone_id}",
        }

    def models(self, tone_id: int) -> dict:
        return models_page(tone_id, {m: model_url(m) for m in self.tones[tone_id]})

    @staticmethod
    def model_bytes(model_id: int) -> bytes:
        return json.dumps({"architecture": "SlimmableContainer", "id": model_id}).encode()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if self.overrides.get(path):
            return self.overrides[path].pop(0)
        if request.url.host == FILES_HOST:  # 서명 주소 — 토큰이 아니라 verify로 연다
            m = re.fullmatch(r"/f(\d+)\.nam", path)
            if m and request.url.params.get("verify") == f"sig{m[1]}":
                return httpx.Response(200, content=self.model_bytes(int(m[1])))
            return httpx.Response(403)
        if request.headers.get("Authorization") != "Bearer access-0":
            return httpx.Response(401)
        if m := re.fullmatch(r"/api/v1/tones/(\d+)", path):
            return httpx.Response(200, json=self.meta(int(m[1])))
        if path == "/api/v1/models":
            tone_id = int(request.url.params["tone_id"])
            if self.models_overrides.get(tone_id):
                return self.models_overrides[tone_id].pop(0)
            return httpx.Response(200, json=self.models(tone_id))
        if m := re.fullmatch(r"/api/v1/models/(\d+)/download/model\.nam", path):
            return httpx.Response(302, headers={"Location": file_url(int(m[1]))})
        return httpx.Response(404)


TONES = {101: [1011, 1012], 102: [1021], 103: [1031]}


def expected_files(tone_ids: list[int]) -> set[str]:
    files: set[str] = set()
    for tone_id in tone_ids:
        base = f"neural-models-t3k/{tone_id}"
        files |= {f"{base}/tone.json", f"{base}/models.json", f"{base}/license.txt"}
        files |= {f"{base}/{m}.nam" for m in TONES[tone_id]}
    return files


def files_under(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def approved(tmp_path: Path) -> tuple[Path, Path]:
    cand_path = tmp_path / "candidates.json"
    cand_path.write_text(t3k.make_candidates("clean", list(TONES), "user").model_dump_json())
    approvals_path = tmp_path / "state" / "approvals.json"
    t3k.approve(cand_path, approvals_path)
    return cand_path, approvals_path


def test_approve_records_sha256_and_ids(tmp_path: Path) -> None:
    cand_path = tmp_path / "candidates.json"
    cand_path.write_text(t3k.make_candidates("clean", [5, 6], "search").model_dump_json())
    approvals_path = tmp_path / "approvals.json"

    t3k.approve(cand_path, approvals_path)
    t3k.approve(cand_path, approvals_path)

    record = {
        "candidates_sha256": hashlib.sha256(cand_path.read_bytes()).hexdigest(),
        "archetype": "clean",
        "tone_ids": [5, 6],
    }
    assert json.loads(approvals_path.read_text()) == {"approvals": [record, record]}


def test_approve_empty_candidate_file_raises(tmp_path: Path) -> None:
    cand_path = tmp_path / "candidates.json"
    cand_path.write_text(json.dumps({"archetype": "a", "source": "user", "tone_ids": []}))
    with pytest.raises(ValidationError) as e:
        t3k.approve(cand_path, tmp_path / "approvals.json")
    assert [(x["loc"], x["type"]) for x in e.value.errors()] == [(("tone_ids",), "too_short")]


def test_download_before_approval_raises_with_zero_requests(
    tmp_path: Path, token_path: Path
) -> None:
    cand_path = tmp_path / "candidates.json"
    cand_path.write_text(t3k.make_candidates("clean", list(TONES), "user").model_dump_json())
    client, rec = make_client(FakeApi(TONES), token_path, FakeClock())

    with pytest.raises(t3k.ApprovalError):
        t3k.download(client, cand_path, tmp_path / "approvals.json", root=tmp_path / "t3k")
    assert rec.requests == []
    assert files_under(tmp_path) == {"candidates.json", "secrets/t3k_token.json"}


def test_download_after_candidates_changed_raises_with_zero_requests(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    cand_path.write_text(t3k.make_candidates("clean", [101, 999], "user").model_dump_json())
    client, rec = make_client(FakeApi(TONES), token_path, FakeClock())

    with pytest.raises(t3k.ApprovalError):
        t3k.download(client, cand_path, approvals_path, root=tmp_path / "t3k")
    assert rec.requests == []


def test_download_id_outside_approved_list_rejected(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    client, rec = make_client(FakeApi(TONES), token_path, FakeClock())

    with pytest.raises(t3k.ApprovalError):
        t3k.download(client, cand_path, approvals_path, root=tmp_path / "t3k", tone_ids=[101, 999])
    assert rec.requests == []


def test_download_writes_only_models_meta_license_and_no_url(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    client, _ = make_client(api, token_path, FakeClock())
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert results == [t3k.ItemResult(tone_id=t, status="downloaded") for t in TONES]
    assert files_under(root) == expected_files(list(TONES))
    base = root / "neural-models-t3k"
    for tone_id, model_ids in TONES.items():
        for m in model_ids:
            assert (base / str(tone_id) / f"{m}.nam").read_bytes() == api.model_bytes(m)
        assert (base / str(tone_id) / "license.txt").read_text() == api.meta(tone_id)["license"]
        names = json.loads((base / str(tone_id) / "models.json").read_text())
        assert names == {str(m): f"model {m}" for m in model_ids}  # 판정 재료: 모델 이름
        assert json.loads((base / str(tone_id) / "tone.json").read_text()) == {
            "id": tone_id,
            "title": f"tone {tone_id}",
            "gear": "amp",
            "license": LICENSES[tone_id % len(LICENSES)],
        }
    all_urls = [
        url(m).encode() for ids in TONES.values() for m in ids for url in (model_url, file_url)
    ]
    stored = [p.read_bytes() for p in root.rglob("*") if p.is_file()]
    assert [u for u in all_urls for content in stored if u in content] == []
    assert [content for content in stored if b"verify=" in content] == []


def test_download_requests_tone_then_a2_model_list_then_each_model_via_file_host(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    client, rec = make_client(FakeApi(TONES), token_path, FakeClock())

    t3k.download(client, cand_path, approvals_path, root=tmp_path / "t3k", tone_ids=[101])

    api_host, bearer = t3k.API_HOST, "Bearer access-0"
    assert [
        (r.url.host, r.url.path, dict(r.url.params), r.headers.get("Authorization"))
        for r in rec.requests
    ] == [
        (api_host, "/api/v1/tones/101", {}, bearer),
        (
            api_host,
            "/api/v1/models",
            {"tone_id": "101", "page_size": "300", "architecture": "2"},
            bearer,
        ),
        (api_host, dl_path(1011), {}, bearer),
        (FILES_HOST, "/f1011.nam", {"verify": "sig1011"}, None),  # 서명 주소에는 토큰을 안 보낸다
        (api_host, dl_path(1012), {}, bearer),
        (FILES_HOST, "/f1012.nam", {"verify": "sig1012"}, None),
    ]


def test_download_subset_of_approved_ids(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    client, _ = make_client(FakeApi(TONES), token_path, FakeClock())
    root = tmp_path / "t3k"
    results = t3k.download(client, cand_path, approvals_path, root=root, tone_ids=[102])
    assert results == [t3k.ItemResult(tone_id=102, status="downloaded")]
    assert files_under(root) == expected_files([102])


def test_429_waits_retry_after_then_succeeds(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    assert t3k.MAX_RETRY_AFTER_S == 120
    retry_after = [str(t3k.MAX_RETRY_AFTER_S), "2"]  # 상한까지는 기다린다
    api.overrides[dl_path(1021)] = [
        httpx.Response(429, headers={"Retry-After": s}) for s in retry_after
    ]
    clock = FakeClock()
    client, rec = make_client(api, token_path, clock)
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert clock.sleeps == [float(s) for s in retry_after]
    assert rec.paths.count(dl_path(1021)) == len(retry_after) + 1
    assert results == [t3k.ItemResult(tone_id=t, status="downloaded") for t in TONES]
    assert files_under(root) == expected_files(list(TONES))


def test_429_more_than_3_retries_fails_only_that_item(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    attempts = t3k.MAX_429_RETRIES + 1
    api.overrides[dl_path(1021)] = [
        httpx.Response(429, headers={"Retry-After": "1"}) for _ in range(attempts)
    ]
    clock = FakeClock()
    client, rec = make_client(api, token_path, clock)
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert t3k.MAX_429_RETRIES == 3
    assert clock.sleeps == [1.0] * t3k.MAX_429_RETRIES
    assert rec.paths.count(dl_path(1021)) == attempts
    assert results == [
        t3k.ItemResult(tone_id=101, status="downloaded"),
        t3k.ItemResult(tone_id=102, status="failed", reason="요청 한도 초과(429)"),
        t3k.ItemResult(tone_id=103, status="downloaded"),
    ]
    assert files_under(root) == expected_files([101, 103])


def test_429_without_retry_after_fails_item(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    api.overrides["/api/v1/tones/102"] = [httpx.Response(429)]
    clock = FakeClock()
    client, _ = make_client(api, token_path, clock)

    results = t3k.download(client, cand_path, approvals_path, root=tmp_path / "t3k")

    assert clock.sleeps == []
    assert results[1] == t3k.ItemResult(
        tone_id=102, status="failed", reason="429 응답에 Retry-After 없음"
    )
    assert [r.status for r in results] == ["downloaded", "failed", "downloaded"]


@pytest.mark.parametrize("path", ["/api/v1/tones/102", dl_path(1021)])
def test_403_fails_item_as_partner_only(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path], path: str
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    api.overrides[path] = [httpx.Response(403)]
    client, _ = make_client(api, token_path, FakeClock())
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert results == [
        t3k.ItemResult(tone_id=101, status="downloaded"),
        t3k.ItemResult(tone_id=102, status="failed", reason=t3k.PARTNER_ONLY),
        t3k.ItemResult(tone_id=103, status="downloaded"),
    ]
    assert t3k.PARTNER_ONLY == "파트너 전용"
    assert files_under(root) == expected_files([101, 103])


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(200, content=b"{broken"), "응답 형식 오류: <본문>: json_invalid"),
        (
            httpx.Response(200, json={"id": 101, "title": "no license"}),
            "응답 형식 오류: license: missing",
        ),
        # 제목·모델 이름은 의미 등급의 판정 재료라 다운로드에서 거른다
        (httpx.Response(200, json={"id": 101, "license": "t3k"}), "응답 형식 오류: title: missing"),
        (
            httpx.Response(200, json={"id": 101, "license": "t3k", "title": ""}),
            "응답 형식 오류: title: string_too_short",
        ),
    ],
)
def test_malformed_tone_meta_fails_item_with_explicit_reason(
    tmp_path: Path,
    token_path: Path,
    approved: tuple[Path, Path],
    response: httpx.Response,
    reason: str,
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    api.overrides["/api/v1/tones/101"] = [response]
    client, _ = make_client(api, token_path, FakeClock())
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert [(r.tone_id, r.status) for r in results] == [
        (101, "failed"),
        (102, "downloaded"),
        (103, "downloaded"),
    ]
    assert results[0].reason == reason
    assert files_under(root) == expected_files([102, 103])


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(403), t3k.PARTNER_ONLY),
        (httpx.Response(200, content=b"{broken"), "응답 형식 오류: <본문>: json_invalid"),
        (
            httpx.Response(200, json={"data": [{"id": 1021, "model_url": model_url(1021)}]}),
            "응답 형식 오류: data.0.name: missing; total_pages: missing",
        ),
        (
            httpx.Response(200, json=models_page(102, {})),
            "응답 형식 오류: data: too_short",
        ),
        (
            httpx.Response(
                200,
                json={**models_page(102, {}), "data": [{"id": 1021, "name": "", "model_url": "x"}]},
            ),
            "응답 형식 오류: data.0.name: string_too_short",
        ),
        (
            httpx.Response(200, json=models_page(102, {1021: model_url(1021)}, total_pages=2)),
            "모델 목록이 2쪽이다 — 한 쪽(300개)만 받는다",
        ),
    ],
)
def test_model_list_failure_fails_only_that_item(
    tmp_path: Path,
    token_path: Path,
    approved: tuple[Path, Path],
    response: httpx.Response,
    reason: str,
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    api.models_overrides[102] = [response]
    client, rec = make_client(api, token_path, FakeClock())
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert results == [
        t3k.ItemResult(tone_id=101, status="downloaded"),
        t3k.ItemResult(tone_id=102, status="failed", reason=reason),
        t3k.ItemResult(tone_id=103, status="downloaded"),
    ]
    assert rec.paths == [
        "/api/v1/tones/101",
        "/api/v1/models",
        dl_path(1011),
        "/f1011.nam",
        dl_path(1012),
        "/f1012.nam",
        "/api/v1/tones/102",
        "/api/v1/models",
        "/api/v1/tones/103",
        "/api/v1/models",
        dl_path(1031),
        "/f1031.nam",
    ]
    assert files_under(root) == expected_files([101, 103])


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(302), "HTTP 302"),
        (
            httpx.Response(302, headers={"Location": "https://cdn.example.test/x?verify=s"}),
            "모델 리디렉트 대상이 https://*.tone3000.com이 아니다: https://cdn.example.test",
        ),
        (
            httpx.Response(302, headers={"Location": f"http://{FILES_HOST}/f1021.nam?verify=s"}),
            "모델 리디렉트 대상이 https://*.tone3000.com이 아니다: http://files.tone3000.com",
        ),
        (
            httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
            "429 응답의 Retry-After 해석 불가: 'Wed, 21 Oct 2026 07:28:00 GMT'",
        ),
        (
            httpx.Response(429, headers={"Retry-After": str(t3k.MAX_RETRY_AFTER_S + 1)}),
            f"429 응답의 Retry-After {t3k.MAX_RETRY_AFTER_S + 1}초가 상한 "
            f"{t3k.MAX_RETRY_AFTER_S}초를 넘는다",
        ),
    ],
)
def test_other_failures_fail_only_that_item(
    tmp_path: Path,
    token_path: Path,
    approved: tuple[Path, Path],
    response: httpx.Response,
    reason: str,
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    api.overrides[dl_path(1021)] = [response]
    clock = FakeClock()
    client, rec = make_client(api, token_path, clock)
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert results == [
        t3k.ItemResult(tone_id=101, status="downloaded"),
        t3k.ItemResult(tone_id=102, status="failed", reason=reason),
        t3k.ItemResult(tone_id=103, status="downloaded"),
    ]
    assert clock.sleeps == []
    assert sorted({r.url.host for r in rec.requests}) == [FILES_HOST, t3k.API_HOST]
    assert files_under(root) == expected_files([101, 103])


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(302, headers={"Location": file_url(1021)}), "파일 호스트 응답 HTTP 302"),
        (httpx.Response(200, content=b""), "모델 본문이 비어 있다"),
        # 서명 만료 등 파일 호스트의 거절은 토큰 문제도 파트너 전용도 아니다
        (httpx.Response(401), "파일 호스트 응답 HTTP 401"),
        (httpx.Response(403), "파일 호스트 응답 HTTP 403"),
    ],
)
def test_file_host_failure_fails_only_that_item(
    tmp_path: Path,
    token_path: Path,
    approved: tuple[Path, Path],
    response: httpx.Response,
    reason: str,
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    api.overrides["/f1021.nam"] = [response]
    client, rec = make_client(api, token_path, FakeClock())
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert results == [
        t3k.ItemResult(tone_id=101, status="downloaded"),
        t3k.ItemResult(tone_id=102, status="failed", reason=reason),
        t3k.ItemResult(tone_id=103, status="downloaded"),
    ]
    assert rec.paths.count("/f1021.nam") == 1  # 다시 따라가지도, 다시 시도하지도 않는다
    assert [p for p in rec.paths if p == "/api/v1/oauth/token"] == []  # 토큰을 갱신하지 않는다
    assert files_under(root) == expected_files([101, 103])


def raising(api: FakeApi, path: str, exc_type: type[httpx.TransportError], times: int) -> Handler:
    """실제 httpx처럼 전송 오류는 응답이 아니라 예외로 낸다."""
    left = {"n": times}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == path and left["n"] > 0:
            left["n"] -= 1
            raise exc_type("boom", request=request)
        return api(request)

    return handler


def backoffs(n: int) -> list[float]:
    return [t3k.RETRY_BACKOFF_S * 2**i for i in range(n)]


def test_transport_error_is_retried_with_backoff_then_succeeds(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    clock = FakeClock()
    client, rec = make_client(
        raising(FakeApi(TONES), "/api/v1/tones/102", httpx.ConnectTimeout, 2), token_path, clock
    )
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert results == [t3k.ItemResult(tone_id=t, status="downloaded") for t in TONES]
    assert clock.sleeps == backoffs(2)
    assert rec.paths.count("/api/v1/tones/102") == 3
    assert files_under(root) == expected_files(list(TONES))


def test_persistent_transport_error_fails_only_that_item(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    clock = FakeClock()
    client, rec = make_client(
        raising(FakeApi(TONES), "/api/v1/tones/102", httpx.ReadTimeout, 99), token_path, clock
    )
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert results == [
        t3k.ItemResult(tone_id=101, status="downloaded"),
        t3k.ItemResult(tone_id=102, status="failed", reason="전송 오류: ReadTimeout"),
        t3k.ItemResult(tone_id=103, status="downloaded"),
    ]
    assert rec.paths.count("/api/v1/tones/102") == t3k.MAX_ERROR_RETRIES + 1
    assert clock.sleeps == backoffs(t3k.MAX_ERROR_RETRIES)
    assert files_under(root) == expected_files([101, 103])


def test_5xx_is_retried_then_succeeds(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    api.overrides[dl_path(1021)] = [httpx.Response(503), httpx.Response(500)]
    clock = FakeClock()
    client, _ = make_client(api, token_path, clock)

    results = t3k.download(client, cand_path, approvals_path, root=tmp_path / "t3k")

    assert results == [t3k.ItemResult(tone_id=t, status="downloaded") for t in TONES]
    assert clock.sleeps == backoffs(2)


def test_persistent_5xx_fails_only_that_item_with_the_status(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    api.overrides[dl_path(1021)] = [httpx.Response(503)] * (t3k.MAX_ERROR_RETRIES + 1)
    clock = FakeClock()
    client, _ = make_client(api, token_path, clock)
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert results == [
        t3k.ItemResult(tone_id=101, status="downloaded"),
        t3k.ItemResult(tone_id=102, status="failed", reason="HTTP 503"),
        t3k.ItemResult(tone_id=103, status="downloaded"),
    ]
    assert clock.sleeps == backoffs(t3k.MAX_ERROR_RETRIES)
    assert files_under(root) == expected_files([101, 103])


def test_unparseable_redirect_location_fails_only_that_item(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    """httpx가 해석 못 하는 Location을 전송 오류(RemoteProtocolError)로 낸다 — 배치는 계속된다."""
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    bad = {"Location": f"https://{FILES_HOST}:abc/f1021.nam?verify=sig1021"}
    attempts = t3k.MAX_ERROR_RETRIES + 1
    api.overrides[dl_path(1021)] = [httpx.Response(302, headers=bad) for _ in range(attempts)]
    clock = FakeClock()
    client, rec = make_client(api, token_path, clock)
    root = tmp_path / "t3k"

    results = t3k.download(client, cand_path, approvals_path, root=root)

    assert results == [
        t3k.ItemResult(tone_id=101, status="downloaded"),
        t3k.ItemResult(tone_id=102, status="failed", reason="전송 오류: RemoteProtocolError"),
        t3k.ItemResult(tone_id=103, status="downloaded"),
    ]
    assert rec.paths.count(dl_path(1021)) == attempts
    assert clock.sleeps == backoffs(t3k.MAX_ERROR_RETRIES)
    assert files_under(root) == expected_files([101, 103])


def test_client_get_gives_up_with_network_error_after_max_retries(token_path: Path) -> None:
    clock = FakeClock()
    client, rec = make_client(
        raising(FakeApi(TONES), t3k.SEARCH_PATH, httpx.ConnectError, 99), token_path, clock
    )
    with pytest.raises(t3k.NetworkError, match="ConnectError"):
        client.get(f"{API}{t3k.SEARCH_PATH}")
    assert len(rec.requests) == t3k.MAX_ERROR_RETRIES + 1


def test_download_empty_tone_ids_raises_with_zero_requests(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    client, rec = make_client(FakeApi(TONES), token_path, FakeClock())
    with pytest.raises(ValueError, match="받을 tone ID가 비어 있음"):
        t3k.download(client, cand_path, approvals_path, root=tmp_path / "t3k", tone_ids=[])
    assert rec.requests == []


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        (
            "https://cdn.example.test/m/1021?sig=x",
            f"model_url이 https://{t3k.API_HOST}이 아니다: https://cdn.example.test",
        ),
        (
            f"http://{t3k.API_HOST}{dl_path(1021)}",
            f"model_url이 https://{t3k.API_HOST}이 아니다: http://{t3k.API_HOST}",
        ),
        (f"https://{t3k.API_HOST}:abc{dl_path(1021)}", "model_url을 해석할 수 없다"),
    ],
    ids=["foreign-host", "plain-http", "unparseable"],
)
def test_model_url_off_the_api_https_host_fails_the_item_without_a_request_to_it(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path], url: str, reason: str
) -> None:
    cand_path, approvals_path = approved
    api = FakeApi(TONES)
    api.models_overrides[102] = [httpx.Response(200, json=models_page(102, {1021: url}))]
    client, rec = make_client(api, token_path, FakeClock())

    results = t3k.download(client, cand_path, approvals_path, root=tmp_path / "t3k", tone_ids=[102])

    assert results == [t3k.ItemResult(tone_id=102, status="failed", reason=reason)]
    assert rec.paths == ["/api/v1/tones/102", "/api/v1/models"]  # 그 주소로는 토큰도 요청도 안 간다


def test_client_refuses_a_plain_http_url_before_sending_anything(token_path: Path) -> None:
    client, rec = make_client(lambda r: httpx.Response(200), token_path, FakeClock())
    with pytest.raises(
        ValueError, match=f"https가 아닌 주소에는 보내지 않는다: http://{API_HOST_RE}$"
    ):
        client.get(f"http://{t3k.API_HOST}{t3k.SEARCH_PATH}")
    assert rec.requests == []


def test_download_leaves_a_tone_already_on_disk_alone_without_a_request(
    tmp_path: Path, token_path: Path, approved: tuple[Path, Path]
) -> None:
    cand_path, approvals_path = approved
    base = tmp_path / "t3k" / "neural-models-t3k"
    (base / "102").mkdir(parents=True)
    # 같은 경로의 .nam이 바뀌면 프로파일 ID(sha256)가 바뀌어 결과·태그·결정이 고아가 된다
    (base / "102" / "old.nam").write_bytes(b"kept")
    (base / "103").mkdir()
    (base / "103" / "tone.json").write_text("{}", encoding="utf-8")  # 모델 없는 폴더는 받는다
    client, rec = make_client(FakeApi(TONES), token_path, FakeClock())

    results = t3k.download(client, cand_path, approvals_path, root=tmp_path / "t3k")

    assert results == [
        t3k.ItemResult(tone_id=101, status="downloaded"),
        t3k.ItemResult(tone_id=102, status="failed", reason="이미 받은 톤 — 덮어쓰지 않는다"),
        t3k.ItemResult(tone_id=103, status="downloaded"),
    ]
    assert rec.paths == [
        "/api/v1/tones/101",
        "/api/v1/models",
        dl_path(1011),
        "/f1011.nam",
        dl_path(1012),
        "/f1012.nam",
        "/api/v1/tones/103",
        "/api/v1/models",
        dl_path(1031),
        "/f1031.nam",
    ]
    assert (base / "102" / "old.nam").read_bytes() == b"kept"
    assert files_under(tmp_path / "t3k") == expected_files([101, 103]) | {
        "neural-models-t3k/102/old.nam"
    }


def test_download_cut_off_while_writing_leaves_no_model_so_a_rerun_completes(
    tmp_path: Path,
    token_path: Path,
    approved: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cand_path, approvals_path = approved
    root = tmp_path / "t3k"
    write_bytes = Path.write_bytes
    written: list[str] = []

    def disk_full_on_second_file(self: Path, data: bytes) -> int:
        written.append(self.name)
        if len(written) == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        return write_bytes(self, data)

    monkeypatch.setattr(Path, "write_bytes", disk_full_on_second_file)
    client, _ = make_client(FakeApi(TONES), token_path, FakeClock())
    with pytest.raises(OSError, match="No space left"):
        t3k.download(client, cand_path, approvals_path, root=root, tone_ids=[101])
    # 반쪽 톤에 .nam이 남으면 '이미 받은 톤'으로 보여 다시 받을 수 없다
    tone_dir = root / "neural-models-t3k" / "101"
    assert sorted(p.name for p in tone_dir.iterdir()) == ["1011.nam.part"]
    monkeypatch.setattr(Path, "write_bytes", write_bytes)

    results = t3k.download(client, cand_path, approvals_path, root=root, tone_ids=[101])

    assert results == [t3k.ItemResult(tone_id=101, status="downloaded")]
    assert files_under(root) == expected_files([101])


# ---------- 페달에 넣을 톤 객체(`upload`) ----------


def test_pedal_tone_is_the_tone_with_its_a2_models_as_the_api_gave_them(token_path: Path) -> None:
    api = FakeApi(TONES)
    client, rec = make_client(api, token_path, FakeClock())

    got = t3k.pedal_tone(client, 101)

    # Darkglass Suite가 페달에 보내는 모양: 톤 객체 + List Models(A2) 항목을 URL까지 그대로
    assert got == {**api.meta(101), "a2_models": api.models(101)["data"]}
    assert [(r.url.path, dict(r.url.params)) for r in rec.requests] == [
        ("/api/v1/tones/101", {}),
        ("/api/v1/models", {"tone_id": "101", "page_size": "300", "architecture": "2"}),
    ]


def test_pedal_tone_stops_at_a_tone_the_api_does_not_have(token_path: Path) -> None:
    api = FakeApi(TONES)
    api.overrides["/api/v1/tones/101"] = [httpx.Response(404)]
    client, rec = make_client(api, token_path, FakeClock())

    with pytest.raises(t3k.StatusError) as e:
        t3k.pedal_tone(client, 101)

    assert e.value.status == 404
    assert rec.paths == ["/api/v1/tones/101"]


def test_pedal_tone_stops_when_the_api_answers_with_another_tone(token_path: Path) -> None:
    """페달은 받은 톤 객체의 번호로 톤을 둔다 — 톤 폴더 번호와 다르면 다른 자리에 들어간다."""
    api = FakeApi(TONES)
    api.overrides["/api/v1/tones/101"] = [httpx.Response(200, json={**api.meta(101), "id": 202})]
    client, rec = make_client(api, token_path, FakeClock())

    with pytest.raises(t3k.ResponseError, match=r"101.*202"):
        t3k.pedal_tone(client, 101)

    assert rec.paths == ["/api/v1/tones/101"]
