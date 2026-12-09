"""리포트 생성기: 집계 키 화이트리스트, 16행 × 상태 정확히 하나, 모델별 정보 없음."""

import re
from pathlib import Path

import pytest
from pipeline_fixtures import build_library, write_retired_leftovers

from nam_map import gate0, pipeline, report, verify
from nam_map.models import VerificationStatus

USER_ROWS = {2, 3, 10, 13, 15, 16}  # 15: 스킬/MCP 해석이 사용자 확인 대상
# 골든 거리 추천과 그 검증을 다루던 행(2026-11-30 사용자 결정으로 폐기). 번호와 제목은 그대로 둔다
RETIRED_TITLES = {
    5: "추천 자동 검증 ≥ 70%(두 방식)",
    6: "블라인드 청취 7/10",
    7: "추천 합격",
    11: "골든 없음 안내",
    12: "추천 결과 형식",
}
SKILL = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "nam-map" / "SKILL.md"
STATUSES = {s.value for s in VerificationStatus} | {report.RETIRED}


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
    data = report.collect(store, tmp / "defects")
    assert set(data) == report.REPORT_KEYS
    assert set(data["inputs"]) == report.INPUT_KEYS


def test_markdown_has_16_rows_with_exactly_one_status(built):
    store, _, tmp = built
    md = report.render(report.collect(store, tmp / "defects"))
    rows = _rows(md)
    assert [n for n, _ in rows] == list(range(1, 17))
    assert all(s in STATUSES for _, s in rows)
    assert {n for n, s in rows if s == VerificationStatus.NEEDS_USER.value} == USER_ROWS
    assert {n for n, s in rows if s == report.RETIRED} == set(RETIRED_TITLES)


def _section(md: str, no: int) -> list[str]:
    """행별 증거 한 구역의 줄: [제목 줄, "", 증거 줄...]."""
    return md.split(f"\n### {no}. ")[1].split("\n\n### ")[0].splitlines()


def test_retired_rows_keep_their_title_and_say_only_that_the_subject_was_retired(built):
    store, _, tmp = built
    write_retired_leftovers(store)  # 옛 대리 실측·블라인드 채점이 남아 있어도 수치를 싣지 않는다
    data = report.collect(store, tmp / "defects")
    assert data["listening"] == {"gate0_decisions": 0}
    data["smoke"] = {"commands": {"recommend": 0}, "note": "스모크 — 기준 IR 아님"}
    md = report.render(data)
    assert report.RETIRED == "폐기(사용자 결정)"
    note = (
        "2026-11-30 사용자 결정으로 폐기: 추천은 요구사항 기준 서열(`ranking.rank`)로 바뀌었고, "
        "골든 거리 방식과 그 검증(숨긴 골든·대리 실측·블라인드 청취)은 제거됐다"
    )
    assert {n: _section(md, n) for n in RETIRED_TITLES} == {
        n: [f"{title} — {report.RETIRED}", "", f"- {note}"] for n, title in RETIRED_TITLES.items()
    }
    table = [x for x in md.splitlines() if x.startswith("| ")]
    assert [x for x in table if x.endswith(f"| {report.RETIRED} |")] == [
        f"| {n} | {title} | {report.RETIRED} |" for n, title in RETIRED_TITLES.items()
    ]


@pytest.mark.parametrize(
    ("smoke", "want"),
    [
        (None, "- 스모크 미실행"),
        (
            {"commands": {"recommend": 0, "report": 0}, "note": "스모크 — 기준 IR 아님"},
            "- 스모크(전 하위 명령, 합성 DI): {'recommend': 0, 'report': 0}",
        ),
    ],
)
def test_row16_smoke_evidence_is_the_recorded_exit_codes(built, smoke, want):
    store, _, tmp = built
    data = report.collect(store, tmp / "defects")
    data["smoke"] = smoke
    assert _section(report.render(data), 16)[3] == want


def test_row15_cites_the_placed_skill_and_the_user_part(built):
    store, _, tmp = built
    md = report.render(report.collect(store, tmp / "defects"))
    section = md.split("### 15.")[1].split("### 16.")[0]
    assert ".claude/skills/nam-map/SKILL.md" in section
    assert "사용자 몫: MCP 서버 없이 스킬+CLI로" in section


def test_skill_is_placed_where_claude_code_reads_it():
    assert SKILL.is_file()
    assert SKILL.read_text(encoding="utf-8").splitlines()[:2] == ["---", "name: nam-map"]


def test_markdown_has_no_profile_ids_or_file_names(built):
    store, entries, tmp = built
    md = report.render(report.collect(store, tmp / "defects"))
    assert re.findall(r"[0-9a-f]{64}", md) == []
    assert [e.path.name for e in entries if e.path.name in md] == []
    assert [e.spec.tone for e in entries if f"{e.spec.tone}/" in md] == []


def test_qtech_line_follows_a_calibration_set_that_moved(tmp_path):
    store, entries = build_library(tmp_path)
    irs = gate0.synth_cab_responses(4)
    pipeline.calibrate_gate0(store, irs[:2], irs[2:])
    pipeline.calibrate_qtech(store)

    def after_the_qtech_line() -> tuple[str, int]:
        md = report.render(report.collect(store, tmp_path / "defects"))
        lines = md.splitlines()
        i = next(i for i, x in enumerate(lines) if x.startswith("- Q_tech 조정: "))
        return lines[i + 1], md.count(pipeline.QTECH_STALE)

    assert after_the_qtech_line()[1] == 0
    assert after_the_qtech_line()[0].startswith("- validation_esr 보유: ")
    used = pipeline.qtech_calibration_ids(store, pipeline.list_profiles(store))
    next(e for e in entries if e.profile_id == used[0]).path.unlink()  # 조정에 쓴 캡처가 빠졌다
    # 리포트가 점수를 낼 때 지금 모집단으로 다시 조정한다 — 낡았다는 줄이 붙지 않는다
    # (다시 조정할 수 없는 경우인 측정 안 된 캡처가 있으면 리포트 자체를 만들지 않는다)
    assert after_the_qtech_line()[1] == 0
    assert store.read_calibration("qtech_meta")["calibration_profiles"] == len(used) - 1


@pytest.mark.parametrize(("overall", "want"), [(0.95, "통과"), (0.94, "미통과"), (None, "미통과")])
def test_row1_status_follows_defect_regression(built, monkeypatch, overall, want):
    store, _, tmp = built
    rates = None if overall is None else {"regression_overall": overall}
    monkeypatch.setattr(
        verify,
        "defect_rates",
        lambda s, d: None if rates is None else {**_full_rates(), **rates},
    )
    rows = dict(_rows(report.render(report.collect(store, tmp / "defects"))))
    assert rows[1] == want


@pytest.mark.parametrize("override", [{"n_missing": 1}, {"half": "calibration"}])
def test_row1_is_not_passed_on_partial_or_calibration_half(built, monkeypatch, override):
    store, _, tmp = built
    monkeypatch.setattr(verify, "defect_rates", lambda s, d: {**_full_rates(), **override})
    rows = dict(_rows(report.render(report.collect(store, tmp / "defects"))))
    assert rows[1] == VerificationStatus.FAILED.value


def test_row1_evidence_names_the_half_that_was_measured(built, monkeypatch):
    store, _, tmp = built
    monkeypatch.setattr(
        verify, "defect_rates", lambda s, d: {**_full_rates(), "half": "calibration"}
    )
    section = report.render(report.collect(store, tmp / "defects")).split("### 1.")[1]
    section = section.split("### 2.")[0]
    assert section.split("\n- ")[1].startswith("조정용 앰프 전용 Gate 0 pass 3개(2톤)")


def test_row8_reports_cab_labelled_files_and_their_gate0_verdicts(built):
    store, _, tmp = built
    data = report.collect(store, tmp / "defects")
    n = sum(c for k, c in data["gate0_verdicts"].items() if k.startswith("amp_cab/"))
    section = report.render(data).split("### 8.")[1].split("### 9.")[0]
    assert n > 0
    assert f"amp_cab 라벨 {n}개" in section


def test_every_test_file_cited_as_evidence_exists(built):
    store, _, tmp = built
    md = report.render(report.collect(store, tmp / "defects"))
    cited = set(re.findall(r"test_\w+\.py", md))
    tests_dir = Path(__file__).parent
    assert len(cited) > 0
    assert [n for n in sorted(cited) if not (tests_dir / n).is_file()] == []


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
        "line_alias": [0.0, 0.5, 1.0],
        "line_ring": [0.25, 1.0, 1.0],
        "line_gate": [0.0, 0.0, 1.0],
        "line_base_flagged": 0,
    }


def test_report_prints_line_based_detection_and_flagged_originals(built, monkeypatch):
    store, _, tmp = built
    rates = {**_full_rates(), "n_missing": 1, "line_base_flagged": 2}
    monkeypatch.setattr(verify, "defect_rates", lambda s, d: rates)
    md = report.render(report.collect(store, tmp / "defects"))
    section = md.split("### 2.")[1].split("### 3.")[0]  # 결함 검사 행의 증거다
    kinds = ", ".join(
        f"{name} " + " / ".join(f"{100 * x:.1f}%" for x in rates[f"line_{k}"])
        for k, name in (("alias", "에일리어싱"), ("ring", "링잉"), ("gate", "게이트"))
    )
    measured = rates["n_profiles"] - rates["n_missing"]
    want = (
        f"- 결함 검사 선 기준 검출률(강도 약 / 중 / 강): {kinds}; "
        f"원본이 선에 걸린 것 {rates['line_base_flagged']}/{measured}개"
    )
    assert [x for x in section.splitlines() if x.startswith("- 결함 검사 선 기준")] == [want]
    assert md.count(want) == 1


IN_SAMPLE = "선을 채점용 절반의 캡처로 정했다"


@pytest.mark.parametrize(
    ("override", "in_sample_notes"),
    [
        ({}, 1),  # 선을 정한 절반으로 잰 수치다 — 그 사실을 적는다
        ({"half": "calibration"}, 0),  # 선을 정하지 않은 절반: 표본 밖 수치
        ({"line_gate": [1.0, 1.0, 0.5]}, 1),  # 검출률이 낮아도 미통과로 매기지 않는다(합격선 미정)
        (None, 0),  # 결함 주입 결과가 없다
    ],
)
def test_row2_defect_check_reports_numbers_without_a_pass_claim(
    built, monkeypatch, override, in_sample_notes
):
    store, _, tmp = built
    rates = None if override is None else {**_full_rates(), **override}
    monkeypatch.setattr(verify, "defect_rates", lambda s, d: rates)
    md = report.render(report.collect(store, tmp / "defects"))
    # 합격선을 사용자가 정하지 않았다: 엔진이 통과·미통과를 매기지 않는다
    assert dict(_rows(md))[2] == "미검증(사용자 필요)"
    assert [x for x in md.splitlines() if x.startswith("| 2 |")] == [
        "| 2 | 결함 검사: 선 기준 검출률(합격선 미정) | 미검증(사용자 필요) |"
    ]
    section = md.split("### 2.")[1].split("### 3.")[0]
    assert section.count(IN_SAMPLE) == in_sample_notes
    assert section.count("결함 회귀 미실행") == (1 if override is None else 0)


def test_report_refuses_a_library_with_an_unmeasured_included_capture(tmp_path):
    # 9행 "실패 처리"의 통과는 구조로 보장된다: 미측정 포함 캡처가 있으면 리포트를 만들지 않는다
    store, entries = build_library(tmp_path)
    irs = gate0.synth_cab_responses(4)
    pipeline.calibrate_gate0(store, irs[:2], irs[2:])
    pipeline.calibrate_qtech(store)
    pid = next(e.profile_id for e in entries if e.spec.gear_type == "amp")
    (store.results_dir / f"{pid}.json").unlink()
    with pytest.raises(ValueError, match="측정 안 된 포함 프로파일 1개"):
        report.collect(store, tmp_path / "defects")
