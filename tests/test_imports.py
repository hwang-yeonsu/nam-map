"""엔진 import 허용 목록(계획 3.10, 행 15): 표준 라이브러리 + 3.1 의존성뿐, LLM API 없음."""

import ast
import sys
from pathlib import Path

import nam_map

THIRD_PARTY = {
    "httpx",
    "nam",
    "numpy",
    "pydantic",
    "pyloudnorm",
    "scipy",
    "sklearn",
    "soundfile",
    "torch",
}


def _top_level_imports() -> set[str]:
    out = set()
    for path in Path(nam_map.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                out |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                out.add(node.module.split(".")[0])
    return out - {"nam_map"}


def test_engine_imports_are_stdlib_plus_declared_dependencies():
    mods = _top_level_imports()
    assert mods - set(sys.stdlib_module_names) == THIRD_PARTY
