"""리포트 생성기(머지 바 3·4): 집계 키 화이트리스트, 16행 × 상태 정확히 하나, 모델별 정보 없음."""

import re

import numpy as np
import pytest
from pipeline_fixtures import build_library

from nam_map import gate0, pipeline, report, verify
from nam_map.models import VerificationStatus

W = np.linspace(0.1, 1.0, 32)
USER_ROWS = {2, 3, 5, 6, 7, 10, 13, 15, 16}  # 15: 스킬 배치(.claude/skills/)가 사용자 몫
STATUSES = {s.value for s in VerificationStatus}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("rep")
    store, entries = build_library(tmp)
    irs = gate0.synth_cab_responses(4)
    pipeline.calibrate_gate0(store, irs[:2], irs[2:])
    pipeline.calibrate_qtech(store)
    return store, entries, tmp


def _rows(md: str) -> list[tuple[int, str]]:
    out = []
    for line in md.splitlines():
        m = re.match(r"^\| (\d+) \| .* \| ([^|]+) \|$", line)
        if m:
            out.append((int(m.group(1)), m.group(2).strip()))
    return out


def test_collect_keys_equal_whitelist(built):
    store, _, tmp = built
    data = report.collect(store, W, tmp / "defects")
    assert set(data) == report.REPORT_KEYS
    assert set(data["inputs"]) == report.INPUT_KEYS


def test_markdown_has_16_rows_with_exactly_one_status(built):
    store, _, tmp = built
    md = report.render(report.collect(store, W, tmp / "defects"))
    rows = _rows(md)
    assert [n for n, _ in rows] == list(range(1, 17))
    assert all(s in STATUSES for _, s in rows)
    assert {n for n, s in rows if s == VerificationStatus.NEEDS_USER.value} == USER_ROWS


def test_markdown_has_no_profile_ids_or_file_names(built):
    store, entries, tmp = built
    md = report.render(report.collect(store, W, tmp / "defects"))
    assert re.findall(r"[0-9a-f]{64}", md) == []
    assert [e.path.name for e in entries if e.path.name in md] == []
    assert [e.spec.tone for e in entries if f"{e.spec.tone}/" in md] == []


@pytest.mark.parametrize(("overall", "want"), [(0.95, "통과"), (0.94, "미통과"), (None, "미통과")])
def test_row1_status_follows_defect_regression(built, monkeypatch, overall, want):
    store, _, tmp = built
    rates = None if overall is None else {"regression_overall": overall}
    monkeypatch.setattr(
        verify,
        "defect_rates",
        lambda s, d: None if rates is None else {**_full_rates(), **rates},
    )
    rows = dict(_rows(report.render(report.collect(store, W, tmp / "defects"))))
    assert rows[1] == want


def _full_rates():
    return {
        "regression_overall": 1.0,
        "regression_alias": 1.0,
        "regression_ring": 1.0,
        "regression_gate": 1.0,
        "n_profiles": 3,
        "n_tones": 2,
        "n_variants": 9,
        "n_missing": 0,
        "half": "scoring",
    }


def test_row12_follows_smoke_recommend_exit(built):
    store, _, tmp = built
    data = report.collect(store, W, tmp / "defects")
    assert dict(_rows(report.render(data)))[12] == "미통과"  # 스모크 기록 없음
    data["smoke"] = {"commands": {"recommend": 0}, "note": "스모크 — 기준 IR 아님"}
    assert dict(_rows(report.render(data)))[12] == "통과"
