"""저장소가 지키는 약속: 엔진은 TONE3000 밖으로 나가지 않는다(LLM 호출 없음), 스킬이 모든 명령을
알려 준다, 받은 모델·IR·비밀은 커밋되지 않는다."""

import ast
import re
import subprocess
from argparse import _SubParsersAction
from pathlib import Path

import pytest

import nam_map
from nam_map import cli

ROOT = Path(__file__).resolve().parents[1]
SRC = Path(nam_map.__file__).parent
SKILL = ROOT / ".claude" / "skills" / "nam-map" / "SKILL.md"
# 네트워크로 나갈 수 있는 모듈. LLM SDK(anthropic·openai …)는 test_imports의 허용 목록이 막는다
NETWORK = ("httpx", "requests", "aiohttp", "urllib.request", "http.client", "socket", "ssl")


def _sources() -> dict[str, str]:
    return {p.stem: p.read_text(encoding="utf-8") for p in sorted(SRC.glob("*.py"))}


def test_the_only_hosts_in_the_engine_are_tone3000_and_loopback():
    hosts = {h for text in _sources().values() for h in re.findall(r"https?://([\w.-]+)", text)}
    assert hosts == {"www.tone3000.com", "127.0.0.1"}


def _imports(text: str) -> set[str]:
    """모듈이 import하는 이름 전부. `from a import b`는 `a`와 `a.b` 둘 다(b가 모듈일 수 있다)."""
    out = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out |= {node.module} | {f"{node.module}.{a.name}" for a in node.names}
    return out


def _is_network(name: str) -> bool:
    return any(name == m or name.startswith(f"{m}.") for m in NETWORK)


@pytest.mark.parametrize(
    "line",
    ["import httpx", "import os, httpx", "from urllib import request", "from http import client"],
)
def test_the_network_import_check_sees_every_spelling(line):
    assert any(map(_is_network, _imports(line)))


def test_only_the_tone3000_client_and_its_command_import_a_network_client():
    users = {name for name, text in _sources().items() if any(map(_is_network, _imports(text)))}
    assert users == {"cli", "t3k"}


def _text_io_encodings(text: str) -> list[tuple[int, str]]:
    """read_text·write_text 호출마다 (줄, encoding). 키워드 없음은 "", 리터럴 아님은 "<변수>"."""
    out = []
    for node in ast.walk(ast.parse(text)):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("read_text", "write_text")
        ):
            continue
        enc = next((k.value for k in node.keywords if k.arg == "encoding"), None)
        match enc:
            case None:
                out.append((node.lineno, ""))
            case ast.Constant(value=str(v)):
                out.append((node.lineno, v))
            case _:
                out.append((node.lineno, "<변수>"))
    return out


@pytest.mark.parametrize(
    ("code", "want"),
    [
        ("p.read_text()", [""]),
        ('p.write_text(s, encoding="utf8")', ["utf8"]),
        ("p.read_text(encoding=ENC)", ["<변수>"]),
        ('a.write_text(b.read_text(encoding="utf-8"))', ["", "utf-8"]),
        ('a.write_text("x"); b.read_text(encoding="utf-8")', ["", "utf-8"]),
    ],
)
def test_the_utf8_check_sees_every_call_on_its_own(code, want):
    assert sorted(enc for _, enc in _text_io_encodings(code)) == want


def test_every_text_read_and_write_in_the_engine_names_utf8():
    """로캘 기본 인코딩에 기대지 않는다. ruff PLW1514는 미리 보기이고 변수에는 못 쓴다."""
    calls = {name: _text_io_encodings(text) for name, text in _sources().items()}
    assert sum(map(len, calls.values())) > 0  # 빈 목록으로 통과하지 않게
    bad = [(name, line, enc) for name, cs in calls.items() for line, enc in cs if enc != "utf-8"]
    assert bad == []


def _commands() -> list[str]:
    """CLI 하위 명령. 동작(action)을 고르는 명령은 `명령 동작`마다 하나."""
    (sub,) = [a for a in cli.build_parser()._actions if isinstance(a, _SubParsersAction)]
    out = []
    for name, parser in sub.choices.items():
        actions = [a.choices for a in parser._actions if a.dest == "action"]
        out += [f"{name} {act}" for act in actions[0]] if actions else [name]
    return out


def _command_section() -> str:
    """SKILL.md 2절(명령 표). 다른 절의 `label` 같은 JSON 필드 이름과 섞이지 않게 한다."""
    return SKILL.read_text(encoding="utf-8").split("## 2. 명령")[1].split("## 3.")[0]


@pytest.mark.parametrize("command", _commands())
def test_the_skill_lists_every_command(command):
    assert re.search(rf"`(uv run nam-map )?{re.escape(command)}(?![\w-])", _command_section())


def test_the_skill_names_the_tone3000_client_id_variable():
    assert f"`{cli.T3K_CLIENT_ENV}`" in _command_section()


RUNBOOK = ROOT / "docs" / "runbook.md"


def _versions() -> list[str]:
    """캐시를 무효로 만드는 버전 상수(`모듈.이름_VERSION`)."""
    return sorted(
        f"{module}.{name}"
        for module, text in _sources().items()
        for name in re.findall(r"^([A-Z_]+_VERSION)\s*[:=]", text, re.M)
    )


def test_version_constants_are_found():
    assert {"store.ENGINE_VERSION", "render.RENDER_VERSION"} <= set(_versions())


@pytest.mark.parametrize("version", _versions())
def test_the_runbook_says_what_to_do_when_a_version_goes_up(version):
    assert f"`{version}`" in RUNBOOK.read_text(encoding="utf-8")


@pytest.mark.parametrize("doc", [ROOT / "CLAUDE.md", SKILL])
def test_the_agent_docs_point_to_the_runbook(doc):
    assert "`docs/runbook.md`" in doc.read_text(encoding="utf-8")


def _git(*args: str) -> subprocess.CompletedProcess:
    """저장소의 규칙만 본다 — 사용자 전역 ignore(~/.config/git/ignore)는 끈다."""
    cmd = ["git", "-C", str(ROOT), "-c", "core.excludesFile=/dev/null", *args]
    return subprocess.run(cmd, capture_output=True, text=True)


@pytest.mark.parametrize(
    "path",
    [
        "local/t3k/neural-models-t3k/1/2.nam",
        "local/secrets/t3k_token.json",
        "elsewhere/secrets/t3k_token.json",  # 토큰은 `--root` 아래로 간다
        "elsewhere/model.nam",
        "elsewhere/ir.wav",
        ".claude/settings.local.json",
        ".venv/bin/python",
    ],
)
def test_models_irs_local_data_and_secrets_are_ignored(path):
    assert _git("check-ignore", "--no-index", "-q", path).returncode == 0


def test_no_tracked_file_matches_an_ignore_rule():
    r = _git("ls-files", "--cached", "--ignored", "--exclude-standard")
    assert (r.returncode, r.stdout) == (0, "")
