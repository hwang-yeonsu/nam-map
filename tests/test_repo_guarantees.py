"""저장소가 지키는 약속: 엔진은 TONE3000 밖으로 나가지 않는다(LLM 호출 없음), 스킬이 모든 명령을
알려 준다, 받은 모델·IR·비밀은 커밋되지 않는다."""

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
NETWORK_MODULES = {"httpx", "requests", "urllib.request", "http.client", "socket", "aiohttp"}


def _sources() -> dict[str, str]:
    return {p.stem: p.read_text(encoding="utf-8") for p in sorted(SRC.glob("*.py"))}


def test_the_only_hosts_in_the_engine_are_tone3000_and_loopback():
    hosts = {h for text in _sources().values() for h in re.findall(r"https?://([\w.-]+)", text)}
    assert hosts == {"www.tone3000.com", "127.0.0.1"}


def test_only_the_tone3000_client_and_its_command_import_a_network_client():
    users = {
        name
        for name, text in _sources().items()
        for mod in NETWORK_MODULES
        if re.search(rf"^\s*(import {re.escape(mod)}\b|from {re.escape(mod)} import)", text, re.M)
    }
    assert users == {"cli", "t3k"}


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


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)


@pytest.mark.parametrize(
    "path",
    [
        "local/t3k/neural-models-t3k/1/2.nam",
        "local/secrets/t3k_token.json",
        "elsewhere/model.nam",
        "elsewhere/ir.wav",
        ".claude/settings.local.json",
        ".venv/bin/python",
    ],
)
def test_models_irs_local_data_and_secrets_are_ignored(path):
    assert _git("check-ignore", "--no-index", "-q", path).returncode == 0


def test_no_tracked_file_matches_an_ignore_rule():
    assert _git("ls-files", "--cached", "--ignored", "--exclude-standard").stdout == ""
