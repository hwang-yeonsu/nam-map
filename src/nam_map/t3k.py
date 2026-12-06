"""TONE3000 클라이언트: OAuth 2.0 + PKCE, 검색, 승인 게이트, 요청률 제한, 다운로드.

공식 문서(https://www.tone3000.com/api, 2026-11-29 대조)로 확인된 것: PKCE(S256) 인가·토큰 주소,
`GET /api/v1/tones/search`의 `query`·`gears`·`sort`·`page_size ≤ 25`와 `data` 봉투,
`GET /api/v1/tones/{id}`(모델 목록 없음), `GET /api/v1/models?tone_id=`(쪽당 최대 300, A2가 기본),
분당 100 요청 한도, 톤 zip 403(파트너 전용).
실계정으로 확인된 것(2026-11-29): `model_url`은 API 호스트의 경로이고, 본문 없는 302로
파일 호스트(files.tone3000.com)의 서명 주소(`verify=`)를 준다.
문서에 없는 것은 "가정(문서 미확인)"으로 표시했다.
"""

import base64
import hashlib
import json
import re
import secrets
import sys
import time
import webbrowser
from collections import deque
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Literal, get_args
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from pydantic import BaseModel, Field, ValidationError

from nam_map.store import write_bytes_atomic

API_BASE = "https://www.tone3000.com"
API_HOST = httpx.URL(API_BASE).host
AUTHORIZE_URL = f"{API_BASE}/api/v1/oauth/authorize"
TOKEN_URL = f"{API_BASE}/api/v1/oauth/token"
SEARCH_PATH = "/api/v1/tones/search"
TONE_PATH = "/api/v1/tones/{tone_id}"
MODELS_PATH = "/api/v1/models"
MODELS_PAGE_SIZE = 300  # 문서의 최대값
FILE_HOST_SUFFIX = ".tone3000.com"  # 모델 다운로드가 리디렉트해도 되는 호스트
REDIRECTS = (301, 302, 303, 307, 308)

RATE_LIMIT_MAX = 90  # 공식 한도 100/분보다 여유를 둔다
RATE_LIMIT_WINDOW_S = 60.0
MAX_429_RETRIES = 3
MAX_RETRY_AFTER_S = 120  # 분당 한도라 보통 1분 안에 풀린다 — 그보다 훨씬 길면 기다리지 않는다
MAX_ERROR_RETRIES = 3  # 5xx·전송 오류. 대기는 RETRY_BACKOFF_S × 2^n
RETRY_BACKOFF_S = 2.0
MAX_CANDIDATES = 20
MAX_PAGE_SIZE = 25
PARTNER_ONLY = "파트너 전용"
DEFAULT_TOKEN_PATH = Path("local/secrets/t3k_token.json")
DEFAULT_ROOT = Path("local/t3k")
DEFAULT_LOGIN_PORT = 8976  # 가정(문서 미확인): 앱에 등록한 루프백 리디렉트 포트
LOGIN_TIMEOUT_S = 600.0  # 사람이 주소를 브라우저로 옮겨 로그인할 시간

Gear = Literal["amp", "amp-cab"]


class T3kError(Exception):
    """TONE3000 클라이언트 오류의 기반."""


class ApprovalError(T3kError):
    """승인 기록이 없거나 후보 목록·ID가 승인과 맞지 않는다. 네트워크 호출 전에 난다."""


class AuthError(T3kError):
    """토큰이 없거나 갱신해도 인증이 안 된다."""


class ResponseError(T3kError):
    """응답 본문이 기대한 형식이 아니다."""


class NetworkError(T3kError):
    """재시도해도 전송 오류(타임아웃·연결 실패)가 계속된다."""


class StatusError(T3kError):
    def __init__(self, status: int, reason: str | None = None) -> None:
        self.status = status
        super().__init__(reason or f"HTTP {status}")


class Token(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int
    token_type: str


class ToneSummary(BaseModel):
    id: int


class SearchPage(BaseModel):
    data: list[ToneSummary]


class ModelRef(BaseModel):
    id: int
    name: str = Field(min_length=1)  # 의미 등급 판정 재료(models.json)
    model_url: str


class ToneMeta(BaseModel):
    license: str
    title: str = Field(min_length=1)  # tone.json → `nam-map captures`의 톤 제목


class ModelPage(BaseModel):
    data: list[ModelRef] = Field(min_length=1)
    total_pages: int


class Candidates(BaseModel):
    archetype: str
    source: Literal["search", "user"]
    tone_ids: list[int] = Field(min_length=1, max_length=MAX_CANDIDATES)


class ApprovalRecord(BaseModel):
    candidates_sha256: str
    archetype: str
    tone_ids: list[int]


class Approvals(BaseModel):
    approvals: list[ApprovalRecord]


class ItemResult(BaseModel):
    tone_id: int
    status: Literal["downloaded", "failed"]
    reason: str | None = None


def _parse[M: BaseModel](resp: httpx.Response, model: type[M]) -> M:
    try:
        return model.model_validate_json(resp.content)
    except ValidationError as exc:
        # 입력값(다운로드 URL이 들어 있을 수 있음)은 메시지에 넣지 않는다
        detail = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or '<본문>'}: {e['type']}" for e in exc.errors()
        )
        raise ResponseError(f"응답 형식 오류: {detail}") from None


# ---------- OAuth 2.0 + PKCE ----------


def make_pkce_pair() -> tuple[str, str]:
    """(verifier, challenge). verifier는 86자 URL-safe, challenge = base64url(sha256) 패딩 없음."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def authorization_url(client_id: str, redirect_uri: str, challenge: str, state: str) -> str:
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def save_token(token: Token, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # 제자리에 덮어쓰다 끊기면 회전된 refresh_token을 잃는다. 임시 파일(0600)에 쓰고 바꾼다
    write_bytes_atomic(path, token.model_dump_json().encode())


def load_token(path: Path) -> Token:
    if not path.exists():
        raise AuthError(f"토큰 파일 없음: {path}. 먼저 `nam-map t3k login`을 실행하세요")
    return Token.model_validate_json(path.read_bytes())


def _token_from(resp: httpx.Response, path: Path) -> Token:
    if resp.status_code != 200:
        raise AuthError(f"토큰 요청 실패: HTTP {resp.status_code}")
    token = _parse(resp, Token)
    save_token(token, path)
    return token


def exchange_code(
    http: httpx.Client,
    client_id: str,
    code: str,
    verifier: str,
    redirect_uri: str,
    token_path: Path = DEFAULT_TOKEN_PATH,
) -> Token:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
    }
    return _token_from(http.post(TOKEN_URL, data=data), token_path)


def login(
    http: httpx.Client,
    client_id: str,
    token_path: Path = DEFAULT_TOKEN_PATH,
    port: int = DEFAULT_LOGIN_PORT,
    open_browser: Callable[[str], Any] = webbrowser.open,
    timeout_s: float = LOGIN_TIMEOUT_S,
) -> Token:
    """브라우저 로그인 → 127.0.0.1 루프백으로 code 수신 → 토큰 교환. 사람이 직접 돌린다.

    이 로그인의 state를 가진 콜백만 받는다 — 다른 요청은 400을 받고 대기는 이어진다.
    `timeout_s` 안에 콜백이 오지 않으면 AuthError.
    """
    verifier, challenge = make_pkce_pair()
    state = secrets.token_urlsafe(16)
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    received: dict[str, str] = {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
            ours = query.get("state") == state and bool(query.keys() & {"code", "error"})
            if ours:
                received.update(query)
            self.send_response(200 if ours else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            text = "로그인 처리됨. 이 창을 닫아도 됩니다." if ours else "이 로그인의 콜백이 아니다."
            self.wfile.write(text.encode())

        def log_message(self, *args: Any) -> None:
            pass

    url = authorization_url(client_id, redirect_uri, challenge, state)
    deadline = time.monotonic() + timeout_s
    # shortcut: 연결만 열고 보내지 않는 요청은 deadline을 넘겨 붙잡는다,
    # 브라우저가 그렇게 막히는 일이 보이면 Callback.timeout을 둘 것
    with HTTPServer(("127.0.0.1", port), Callback) as server:
        # 포트를 잡은 뒤에 찍는다(먼저 찍으면 콜백이 그 포트의 다른 프로세스로 갈 수 있다).
        # 브라우저가 열리지 않아도(WSL 등) 복사해 열 수 있게 한 줄로
        print(f"브라우저에서 이 주소를 열어 로그인하세요:\n{url}", file=sys.stderr, flush=True)
        open_browser(url)
        while not received:
            left = deadline - time.monotonic()
            if left <= 0:
                raise AuthError(f"로그인 콜백을 {timeout_s:g}초 안에 받지 못했다")
            server.timeout = left
            server.handle_request()
    if "code" not in received:
        raise AuthError(f"인가 거부: {received.get('error')}")
    return exchange_code(http, client_id, received["code"], verifier, redirect_uri, token_path)


# ---------- 요청률 제한 ----------


class RateLimiter:
    """슬라이딩 윈도: 어떤 window_s 구간에서도 max_requests를 넘지 않는다."""

    def __init__(
        self,
        max_requests: int = RATE_LIMIT_MAX,
        window_s: float = RATE_LIMIT_WINDOW_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._max = max_requests
        self._window = window_s
        self._clock = clock
        self._sleep = sleep
        self._stamps: deque[float] = deque()

    def acquire(self) -> None:
        while True:
            now = self._clock()
            while self._stamps and self._stamps[0] <= now - self._window:
                self._stamps.popleft()
            if len(self._stamps) < self._max:
                self._stamps.append(now)
                return
            self._sleep(self._stamps[0] + self._window - now)


# ---------- 클라이언트 ----------


def _retry_after(resp: httpx.Response) -> int:
    value = resp.headers.get("Retry-After")
    if value is None:
        raise StatusError(429, "429 응답에 Retry-After 없음")
    if not re.fullmatch(r"[0-9]+", value):
        raise StatusError(429, f"429 응답의 Retry-After 해석 불가: {value!r}")
    if int(value) > MAX_RETRY_AFTER_S:
        raise StatusError(
            429, f"429 응답의 Retry-After {value}초가 상한 {MAX_RETRY_AFTER_S}초를 넘는다"
        )
    return int(value)


class T3kClient:
    """모든 요청(재시도·토큰 갱신 포함)이 하나의 제한기를 거친다."""

    def __init__(
        self,
        http: httpx.Client,
        client_id: str,
        token_path: Path = DEFAULT_TOKEN_PATH,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = http
        self._client_id = client_id
        self._token_path = token_path
        self._limiter = limiter or RateLimiter()
        self._sleep = sleep
        self._token: Token | None = None

    def _send(self, url: str, params: dict[str, str] | None) -> httpx.Response:
        target = httpx.URL(url)
        if target.scheme != "https":  # 토큰·서명 주소를 평문으로 보내지 않는다
            raise ValueError(
                f"https가 아닌 주소에는 보내지 않는다: {target.scheme}://{target.host}"
            )
        if self._token is None:
            self._token = load_token(self._token_path)
        # 토큰은 API 호스트에만 보낸다(리디렉트한 파일 호스트에는 보내지 않는다)
        headers = {}
        if target.host == API_HOST:
            headers["Authorization"] = f"Bearer {self._token.access_token}"
        self._limiter.acquire()
        return self._http.get(url, params=params, headers=headers)

    def _refresh(self) -> None:
        assert self._token is not None  # _send가 먼저 불러 둔다
        data = {
            "grant_type": "refresh_token",
            "refresh_token": self._token.refresh_token,
            "client_id": self._client_id,
        }
        self._limiter.acquire()
        try:
            resp = self._http.post(TOKEN_URL, data=data)
        except httpx.TransportError as exc:
            raise NetworkError(f"전송 오류: {type(exc).__name__}") from None
        self._token = _token_from(resp, self._token_path)

    def get(
        self, url: str, params: dict[str, str] | None = None, follow: bool = False
    ) -> httpx.Response:
        """`follow`면 리디렉트를 한 번만 따라간다(모델 파일용). 대상은 `_file_url`이 검사한다."""
        refreshed = False
        retries = errors = 0
        api = httpx.URL(url).host == API_HOST  # 401은 토큰을 보낸 API 호스트에서만 토큰 문제다
        while True:
            try:
                resp = self._send(url, params)
            except httpx.TransportError as exc:
                # 메시지에 URL(서명 포함)이 들어가지 않게 예외 종류만 남긴다
                if errors >= MAX_ERROR_RETRIES:
                    raise NetworkError(f"전송 오류: {type(exc).__name__}") from None
                self._sleep(RETRY_BACKOFF_S * 2**errors)
                errors += 1
                continue
            match resp.status_code:
                case 401 if api and not refreshed:
                    self._refresh()
                    refreshed = True
                case 401 if api:
                    raise AuthError("토큰을 갱신한 뒤에도 401")
                case 429 if retries < MAX_429_RETRIES:
                    self._sleep(_retry_after(resp))
                    retries += 1
                case 429:
                    raise StatusError(429, "요청 한도 초과(429)")
                case status if status >= 500 and errors < MAX_ERROR_RETRIES:
                    self._sleep(RETRY_BACKOFF_S * 2**errors)
                    errors += 1
                case status if follow and status in REDIRECTS and "location" in resp.headers:
                    try:
                        return self.get(_file_url(resp.headers["location"]))
                    except StatusError as exc:  # 파일 호스트의 거절은 '파트너 전용'이 아니다
                        raise ResponseError(f"파일 호스트 응답 HTTP {exc.status}") from None
                # 그 밖의 3xx는 실패로 본다: 따라가면 엉뚱한 본문을 모델로 저장할 수 있다
                case status if status >= 300:
                    raise StatusError(status)
                case _:
                    return resp


def _file_url(location: str) -> str:
    """모델 다운로드의 리디렉트 대상. 서명 주소라 메시지에는 scheme과 host만 넣는다."""
    target = httpx.URL(location)  # 해석할 수 없는 Location은 httpx가 먼저 전송 오류로 낸다
    if target.scheme != "https" or not target.host.endswith(FILE_HOST_SUFFIX):
        raise ResponseError(
            f"모델 리디렉트 대상이 https://*{FILE_HOST_SUFFIX}이 아니다: "
            f"{target.scheme}://{target.host}"
        )
    return location


# ---------- 검색 · 후보 · 승인 ----------


def search(client: T3kClient, query: str, gear: Gear, page_size: int = MAX_CANDIDATES) -> list[int]:
    """다운로드순 검색 결과의 tone ID.

    `architecture` 필터는 쓰지 않는다(A2 여부는 받은 뒤 로컬 판정).
    """
    if gear not in get_args(Gear):
        raise ValueError(f"gear는 {get_args(Gear)} 중 하나여야 함: {gear!r}")
    if not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError(f"page_size는 1~{MAX_PAGE_SIZE}: {page_size}")
    params = {
        "query": query,
        "gears": gear,
        "sort": "downloads-all-time",
        "page_size": str(page_size),
    }
    page = _parse(client.get(f"{API_BASE}{SEARCH_PATH}", params=params), SearchPage)
    return [tone.id for tone in page.data]


def make_candidates(
    archetype: str, tone_ids: list[int], source: Literal["search", "user"]
) -> Candidates:
    """검색 결과나 사용자가 고른 ID 목록을 아키타입당 최대 20개로 자른다. 빈 목록은 에러."""
    return Candidates(archetype=archetype, source=source, tone_ids=tone_ids[:MAX_CANDIDATES])


def _load_approvals(path: Path) -> Approvals:
    if not path.exists():
        return Approvals(approvals=[])
    return Approvals.model_validate_json(path.read_bytes())


def approve(
    candidates_path: Path, approvals_path: Path, expected_sha256: str | None = None
) -> ApprovalRecord:
    """후보 파일의 sha256과 ID를 승인 기록에 덧붙인다.

    `expected_sha256`이 있으면 사용자가 본 내용과 지금 파일이 같을 때만 기록한다.
    """
    raw = candidates_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ApprovalError("후보 파일이 확인한 뒤 바뀌었다 — 다시 실행해 목록을 확인할 것")
    candidates = Candidates.model_validate_json(raw)
    record = ApprovalRecord(
        candidates_sha256=digest,
        archetype=candidates.archetype,
        tone_ids=candidates.tone_ids,
    )
    approvals = _load_approvals(approvals_path)
    approvals.approvals.append(record)
    write_bytes_atomic(approvals_path, approvals.model_dump_json(indent=2).encode())
    return record


# ---------- 다운로드 ----------


def _strip_urls(value: Any) -> Any:
    # shortcut: 키 이름이 *url인 항목만 지운다,
    # URL이 다른 키에 실리는 응답이 확인되면 값 검사로 넓힐 것
    match value:
        case dict():
            return {k: _strip_urls(v) for k, v in value.items() if not k.lower().endswith("url")}
        case list():
            return [_strip_urls(v) for v in value]
        case _:
            return value


def _model_bytes(client: T3kClient, model_url: str) -> bytes:
    """model_url은 API 호스트의 https 주소여야 한다(실계정 관측) — 아니면 요청하지 않는다."""
    try:
        target = httpx.URL(model_url)
    except httpx.InvalidURL:
        raise ResponseError("model_url을 해석할 수 없다") from None
    if target.scheme != "https" or target.host != API_HOST:
        raise ResponseError(
            f"model_url이 https://{API_HOST}이 아니다: {target.scheme}://{target.host}"
        )
    content = client.get(model_url, follow=True).content
    if not content:
        raise ResponseError("모델 본문이 비어 있다")
    return content


def _a2_models(client: T3kClient, tone_id: int) -> tuple[ModelPage, list[dict[str, Any]]]:
    """톤의 A2 모델 목록(List Models). (검증한 쪽, 응답 항목 그대로).

    톤 상세에는 모델 목록이 없다 — 따로 받는다. A2만(문서 기본값을 명시).
    """
    params = {"tone_id": str(tone_id), "page_size": str(MODELS_PAGE_SIZE), "architecture": "2"}
    resp = client.get(f"{API_BASE}{MODELS_PATH}", params=params)
    page = _parse(resp, ModelPage)
    if page.total_pages > 1:
        # shortcut: 한 쪽만 받는다, 모델이 300개를 넘는 톤이 나오면 쪽을 따라 돌 것
        raise ResponseError(
            f"모델 목록이 {page.total_pages}쪽이다 — 한 쪽({MODELS_PAGE_SIZE}개)만 받는다"
        )
    return page, resp.json()["data"]


def pedal_tone(client: T3kClient, tone_id: int) -> dict[str, Any]:
    """페달에 톤을 넣을 때 함께 보내는 TONE3000 톤 객체(`t3k_tone`).

    Darkglass Suite 6.10.0은 TONE3000 톤 객체에 List Models(A2) 항목을 `a2_models`로 붙여 보낸다.
    페달이 어느 필드를 쓰는지 몰라 응답을 URL까지 그대로 넘긴다(로컬 `tone.json`은 URL을 지웠다).
    """
    resp = client.get(f"{API_BASE}{TONE_PATH.format(tone_id=tone_id)}")
    # 페달은 이 객체의 번호로 톤을 둔다 — 톤 폴더 번호와 다르면 다른 자리에 들어간다
    if (got := _parse(resp, ToneSummary).id) != tone_id:
        raise ResponseError(f"톤 {tone_id}을 물었는데 TONE3000이 다른 톤({got})을 줬다")
    _, models = _a2_models(client, tone_id)
    return {**resp.json(), "a2_models": models}


def _download_tone(client: T3kClient, tone_id: int, root: Path) -> ItemResult:
    tone_dir = root / "neural-models-t3k" / str(tone_id)
    # 같은 경로의 .nam이 바뀌면 프로파일 ID(sha256)가 바뀌어 저장된 결과·태그·결정이 고아가 된다
    if any(tone_dir.glob("*.nam")):
        return ItemResult(tone_id=tone_id, status="failed", reason="이미 받은 톤 — 덮어쓰지 않는다")
    try:
        resp = client.get(f"{API_BASE}{TONE_PATH.format(tone_id=tone_id)}")
        meta = _parse(resp, ToneMeta)
        page, _ = _a2_models(client, tone_id)
        models = {m.id: _model_bytes(client, m.model_url) for m in page.data}
        names = {str(m.id): m.name for m in page.data}
    except StatusError as exc:
        reason = PARTNER_ONLY if exc.status == 403 else str(exc)
        return ItemResult(tone_id=tone_id, status="failed", reason=reason)
    except (ResponseError, NetworkError) as exc:
        return ItemResult(tone_id=tone_id, status="failed", reason=str(exc))
    # 전부 받은 뒤에만 쓴다: 실패한 톤은 파일을 남기지 않는다
    tone_dir.mkdir(parents=True, exist_ok=True)
    # 모델은 .part로 쓰고 마지막에 이름을 바꾼다 — 쓰다 끊긴 톤에 .nam이 남으면 위 검사에 걸려
    # 다시 받을 수 없다(.part는 라이브러리 목록 `*.nam`에도 잡히지 않는다)
    for model_id, content in models.items():
        (tone_dir / f"{model_id}.nam.part").write_bytes(content)
    tone_json = json.dumps(_strip_urls(resp.json()), ensure_ascii=False, indent=2)
    (tone_dir / "tone.json").write_text(tone_json, encoding="utf-8")
    # 의미 등급의 판정 재료(`nam-map captures`): 채널·세팅·앞단 페달이 모델 이름에 있다
    names_json = json.dumps(names, ensure_ascii=False, indent=2)
    (tone_dir / "models.json").write_text(names_json, encoding="utf-8")
    (tone_dir / "license.txt").write_text(meta.license, encoding="utf-8")
    for model_id in models:
        (tone_dir / f"{model_id}.nam.part").replace(tone_dir / f"{model_id}.nam")
    return ItemResult(tone_id=tone_id, status="downloaded")


def download(
    client: T3kClient,
    candidates_path: Path,
    approvals_path: Path,
    root: Path = DEFAULT_ROOT,
    tone_ids: list[int] | None = None,
) -> list[ItemResult]:
    """승인된 후보 목록의 ID만 받는다. 승인 검사는 어떤 요청보다 먼저 한다.

    톤마다 `root/neural-models-t3k/<tone_id>/`에
    `<model_id>.nam`, `tone.json`(URL 제거), `models.json`(모델 ID → 이름), `license.txt`를 쓴다.
    401(갱신 후)은 AuthError로 전체를 멈추고, 그 밖의 항목 실패는 failed로 남기고 계속한다.
    """
    digest = hashlib.sha256(candidates_path.read_bytes()).hexdigest()
    if not approvals_path.exists():
        raise ApprovalError(f"승인 기록 없음: {approvals_path}. 먼저 `nam-map t3k approve`")
    records = [
        r for r in _load_approvals(approvals_path).approvals if r.candidates_sha256 == digest
    ]
    if not records:
        raise ApprovalError("이 후보 목록(sha256)에 대한 승인 없음: 승인 뒤 바뀌었거나 미승인")
    approved = records[-1].tone_ids
    wanted = approved if tone_ids is None else tone_ids
    if not wanted:
        raise ValueError("받을 tone ID가 비어 있음")
    outside = [t for t in wanted if t not in approved]
    if outside:
        raise ApprovalError(f"승인 목록 밖의 ID: {outside}")
    return [_download_tone(client, t, root) for t in wanted]
