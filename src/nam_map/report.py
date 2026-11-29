"""1단계 실측 리포트(계획 §0 머지 바 3·4, §5). 집계만 내보낸다 — 모델별 점수·목록·ID 없음.

`collect`는 키 화이트리스트(REPORT_KEYS)만 담고, `render`는 인수 조건 16행마다 상태를 정확히
하나("통과" / "미통과" / "미검증(사용자 필요)") 붙인다. 사용자 몫이 있는 행은 부분 증거가
있어도 전체 상태가 "미검증(사용자 필요)"다.
"""

import datetime
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from nam_map import pipeline, verify
from nam_map.models import AdmissionStatus, VerificationStatus
from nam_map.store import Store

PASS, FAIL, USER = (s.value for s in VerificationStatus)
SMOKE_FILE = "verify/smoke.json"  # store.root 아래
REPORT_KEYS = frozenset(
    {
        "generated",
        "inputs",
        "evaluation",
        "split",
        "gate0_calibration",
        "gate0_verdicts",
        "gate0_slopes",
        "gate0_scoring",
        "qtech",
        "defects",
        "proxy",
        "hidden",
        "listening",
        "smoke",
    }
)
INPUT_KEYS = frozenset(
    {
        "files",
        "included",
        "excluded",
        "failed",
        "excluded_reasons",
        "included_labels",
        "esr_files",
    }
)
_DROP_CAL_KEYS = {"input_fingerprint"}  # 프로파일 ID 목록의 지문 — 내보내지 않는다


def _quantiles(values: list[float]) -> list[float] | None:
    return np.percentile(values, [0, 25, 50, 75, 100]).round(2).tolist() if values else None


def _read_json(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None


def collect(store: Store, band_weights: np.ndarray, defects_dir: Path) -> dict:
    profiles = pipeline.list_profiles(store)
    status = Counter(p.admission.status for p in profiles)
    judg = pipeline.gate0_judgments(store, profiles)
    split = pipeline.amp_split(profiles)
    scores = pipeline.qtech_scores(store, profiles)
    log = pipeline.read_eval_log(store)
    cal = store.read_calibration("gate0") or {}
    qmeta = store.read_calibration("qtech_meta") or {}
    data = {
        "generated": datetime.date.today().isoformat(),
        "inputs": {
            "files": len(profiles),
            "included": status[AdmissionStatus.INCLUDED],
            "excluded": status[AdmissionStatus.EXCLUDED],
            "failed": status[AdmissionStatus.FAILED],
            "excluded_reasons": dict(
                Counter(
                    p.admission.reason
                    for p in profiles
                    if p.admission.status is AdmissionStatus.EXCLUDED
                )
            ),
            "included_labels": dict(Counter(p.label for p in pipeline.included(profiles))),
            "esr_files": pipeline.esr_count(profiles),
        },
        "evaluation": {
            "last_measuring_run": log.get("last_measuring_run"),
            "inference_failures": len(log.get("inference_failures", {})),
        },
        "split": {
            name: {
                "profiles": len(side.profile_ids),
                "tones": side.tones,
                "largest_tone_share": round(side.largest_tone_share, 3),
            }
            for name, side in (("calibration", split.calibration), ("scoring", split.scoring))
        },
        "gate0_calibration": {k: v for k, v in cal.items() if k not in _DROP_CAL_KEYS},
        "gate0_verdicts": dict(
            Counter(
                f"{p.label}/{judg[p.profile_id].verdict}"
                for p in pipeline.included(profiles)
                if p.profile_id in judg
            )
        ),
        # 5.5~14 kHz 기울기 사분위(dB/oct): 로컬 amp_cab vs 조정용 앰프 전용
        "gate0_slopes": {
            name: _quantiles(
                [pipeline.gate0_measurement(store, pid).slope_db_per_oct for pid in ids]
            )
            for name, ids in (
                ("amp_cab", [p.profile_id for p in pipeline.included(profiles, "amp_cab")]),
                ("calibration_amp", split.calibration.profile_ids),
            )
        },
        "gate0_scoring": verify.gate0_scoring_status(store, profiles),
        "qtech": {
            "calibration_profiles": qmeta.get("calibration_profiles"),
            "calibration_tones": qmeta.get("calibration_tones"),
            "scored_profiles": len(scores),
            "quantiles": {
                mv: _quantiles([s[mv].q for s in scores.values() if mv in s])
                for mv in ("0.5", pipeline.RANK_MV)
            },
        },
        "defects": verify.defect_rates(store, defects_dir),
        "proxy": verify.read_proxy(store),
        "hidden": verify.hidden(store, band_weights),
        "listening": verify.listening_summary(store),
        "smoke": _read_json(store.root / SMOKE_FILE),
    }
    assert set(data) == REPORT_KEYS and set(data["inputs"]) == INPUT_KEYS
    return data


# ---- 행 ----


@dataclass(frozen=True)
class Row:
    no: int
    title: str
    status: str
    evidence: list[str]


def _pct(x: float | None) -> str:
    return "—" if x is None or x != x else f"{100 * x:.1f}%"


def _line_evidence(r: dict) -> str:
    """결함 검사 선 기준: 종류별 강도 0·1·2 검출률과 정상(원본) 오검출 — 집계만."""
    kinds = ", ".join(
        f"{name} {' / '.join(_pct(x) for x in r[f'line_{k}'])}"
        for k, name in (("alias", "에일리어싱"), ("ring", "링잉"), ("gate", "게이트"))
    )
    return (
        f"결함 검사 선 기준 검출률(강도 약 / 중 / 강): {kinds}; "
        f"정상 오검출 {r['line_base_flagged']}/{r['n_profiles'] - r['n_missing']}개"
    )


def _row1(d: dict) -> Row:
    r = d["defects"]
    title = "Q_tech 자동 회귀 ≥ 95%"
    if r is None:
        return Row(1, title, FAIL, ["결함 회귀 미실행(`nam-map defects run`)"])
    # 조정용 절반은 Q_tech 조정에 쓴 표본이고 누락이 있으면 일부만 잰 비율이다 — 합격 근거가 아니다
    full = r["half"] == "scoring" and r["n_missing"] == 0
    ok = full and r["regression_overall"] >= 0.95
    half = "채점용" if r["half"] == "scoring" else "조정용"
    return Row(
        1,
        title,
        PASS if ok else FAIL,
        [
            f"{half} 앰프 전용 Gate 0 pass {r['n_profiles']}개({r['n_tones']}톤) × 변형 "
            f"{r['n_variants']}개, 누락 {r['n_missing']}: 전체 {_pct(r['regression_overall'])}"
            f" (에일리어싱 {_pct(r['regression_alias'])}, 링잉 {_pct(r['regression_ring'])}, "
            f"게이트 {_pct(r['regression_gate'])})",
            *(
                []
                if full
                else [
                    "합격 근거 아님: 채점용 절반(`defects run --half scoring`)을 누락 없이 "
                    "측정해야 한다"
                ]
            ),
            "무력화 검출 테스트: 지표 하나를 상수로 바꾸면 그 결함 회귀율 < 95%"
            "(tests/test_measure.py)",
            "이 회귀는 '코드가 결함에 반응한다'를 보일 뿐이다. 캡처를 거르는 판정은 "
            "결함 검사(행 2)가 한다",
        ],
    )


def _row2(d: dict) -> Row:
    """결함 검사(엔진 판정): 가장 강한 주입 3종이 모두 선에 걸리고 정상 캡처는 하나도 안 걸린다."""
    r = d["defects"]
    title = "결함 검사: 가장 강한 주입 검출 100%, 정상 오검출 0"
    if r is None:
        return Row(2, title, FAIL, ["결함 회귀 미실행(`nam-map defects run`)"])
    strongest = [r[f"line_{k}"][-1] for k in ("alias", "ring", "gate")]
    ok = r["n_missing"] == 0 and strongest == [1.0] * 3 and r["line_base_flagged"] == 0
    half = "채점용" if r["half"] == "scoring" else "조정용"
    return Row(
        2,
        title,
        PASS if ok else FAIL,
        [
            f"{half} 앰프 전용 Gate 0 pass {r['n_profiles']}개({r['n_tones']}톤), "
            f"누락 {r['n_missing']} — 판정은 엔진이 한다(청취 없음)",
            _line_evidence(r),
            *([] if r["n_missing"] == 0 else ["합격 근거 아님: 누락 없이 측정해야 한다"]),
            "선은 2026-11-29 정상 캡처 실측에서 정한 상수다 — 같은 캡처로 잰 수치는 "
            "표본 내 확인이다",
            "선 경계(바로 아래·같음·위)와 추천·골든 제외 테스트"
            "(tests/test_qtech.py, tests/test_recommend.py, tests/test_archetypes.py)",
        ],
    )


def _row3(d: dict) -> list[str]:
    s, c = d["gate0_scoring"], d["gate0_calibration"]
    out = []
    if c:
        th = c["thresholds"]
        out.append(
            f"조정(조정용 {c['n_negative']}개·{c['calibration_tones']}톤): θ_slope "
            f"{th['theta_slope']:.2f} dB/oct, θ_cep {th['theta_cep']:.2f} dB, 조정용 오탈락 "
            f"{_pct(c['false_reject_rate'])}, 합성 양성 검출 실제 IR {c['real_ir_included']}개 몫 "
            f"{_pct(c['detection_real'])} / 코드 합성 응답 몫 {_pct(c['detection_synth'])}. "
            "임계값 근거는 이 분포뿐(문헌 선례 없음)"
        )
    match s["status"]:
        case "scored":
            r = s["results"]
            out.append(
                "예비 채점(1회, 소모 기록에서): 채점용 앰프 전용 오탈락 "
                f"{_pct(r['false_reject_rate'])} ({r['n_amp']}개·{r['n_amp_tones']}톤, "
                f"{r['basis']}), 로컬 amp_cab 검출 "
                f"{_pct(r['detection_rate'])} ({r['n_amp_cab']}개·{r['n_amp_cab_tones']}톤)"
            )
            miss = []
            if r["false_reject_rate"] > 0.05:
                miss.append(f"오탈락 {_pct(r['false_reject_rate'])} > 5%")
            if r["detection_rate"] < 0.98:
                miss.append(f"검출 {_pct(r['detection_rate'])} < 98%")
            out.append(
                f"예비 수치가 합격선 미달: {', '.join(miss)}" if miss else "예비 수치는 합격선 안"
            )
        case "consumed":
            out.append("채점 세트 소모됨 — 채점 뒤 임계값이 바뀌어 다시 계산하지 않는다")
        case _:
            out.append("예비 채점 미실행")
    sl = d["gate0_slopes"]
    out.append(
        f"5.5~14 kHz 기울기 사분위(dB/oct): 로컬 amp_cab {sl['amp_cab']}, 조정용 앰프 전용 "
        f"{sl['calibration_amp']} — amp_cab이 더 평탄하면 캐비넷 롤오프가 관측되지 않는 것이라 "
        "라벨·캡처 방식을 사용자가 청취로 확인해야 한다(임계값은 이 결과를 보고 바꾸지 않음)"
    )
    out.append("실제 풀리그 약 50개 채점은 사용자 수급 후")
    return out


def _last_run(inp: dict, run: dict | None) -> str:
    head = f"포함 {inp['included']}개 측정(현재 엔진 버전 결과), 추론 실패 {inp['failed']}"
    if run is None:
        return f"{head}; 측정 실행 시간 기록 없음(기록 도입 전 측정)"
    return (
        f"{head}; 마지막 측정 실행 {run['measured']}개, {run['elapsed_s']:.0f}s, "
        f"워커 {run['workers']}"
    )


def _row12(d: dict) -> Row:
    smoke = d["smoke"]
    ok = smoke is not None and smoke["commands"].get("recommend") == 0
    ev = ["형식 테스트: tests/test_recommend.py(상위 5·Q_tech·백분위·분해·ΔEQ 기대값 비교)"]
    ev.append(
        f"스모크: 대리 아키타입으로 `recommend` 종료 코드 {smoke['commands'].get('recommend')}"
        f" — {smoke.get('note', '')}"
        if smoke
        else "스모크 미실행"
    )
    return Row(12, "추천 결과 형식", PASS if ok else FAIL, ev)


def _cab_evidence(verdicts: dict[str, int]) -> str:
    """amp_cab 라벨은 Gate 0 채점용으로 측정한다 — 점수·순위에서 빠지는 경로를 건수로 보인다."""
    cab = {k.split("/", 1)[1]: n for k, n in verdicts.items() if k.startswith("amp_cab/")}
    return (
        f"amp_cab 라벨 {sum(cab.values())}개: Gate 0 판정 {cab}. 'cab'은 점수·순위·톤 맵에서 "
        "빠지고, 'needs_review'는 사용자 청취 결정 전까지 빠진다"
    )


def rows(d: dict) -> list[Row]:
    inp, ev, p, h = d["inputs"], d["evaluation"], d["proxy"], d["hidden"]
    v = d["gate0_verdicts"]
    review = {k: n for k, n in v.items() if k.endswith("/needs_review")}
    proxy = (
        [
            f"대리 실측(판정 아님): 같은 gear_make+gear_model ≥ 3 그룹 {p['n_groups']}개 "
            f"(크기 {p['group_sizes']}), 기준선 {_pct(p['baseline']['rate'])}"
            f"({p['baseline']['trials']}회), 고차원 {_pct(p['high_dim']['rate'])}"
            f"({p['high_dim']['trials']}회)",
            *[
                f"대리 수치가 합격선(70%) 미달: {m} {_pct(p[m]['rate'])}"
                for m in ("baseline", "high_dim")
                if p[m]["rate"] < 0.7
            ],
            "계획은 대리 비율을 낙관적 상한으로 가정했다. 같은 모델 묶음에는 게인·노브 설정이 "
            "다른 캡처가 섞여 톤 아키타입 대리로 맞지 않을 수 있다 — 실제 판정은 골든 지정 뒤",
        ]
        if p
        else ["대리 실측 미실행"]
    )
    hidden = [f"실제 골든 숨긴 골든 {m}: {r['verification']['detail']}" for m, r in h.items()]
    lis = d["listening"]
    user = USER
    return [
        _row1(d),
        _row2(d),
        Row(3, "Gate 0 채점(실제 50개 ≥ 98%, 앰프 전용 오탈락 ≤ 5%)", user, _row3(d)),
        Row(
            4,
            "Gate 0 확인 필요 표시·제외",
            PASS,
            [
                "엇갈림·경계 → needs_review 테스트(tests/test_gate0.py, tests/test_pipeline.py)",
                f"로컬 needs_review: {review}; 사용자 결정 {lis['gate0_decisions']}건",
            ],
        ),
        Row(5, "추천 자동 검증 ≥ 70%(두 방식)", user, [*proxy, *hidden]),
        Row(
            6,
            "블라인드 청취 7/10",
            user,
            [
                "시행 생성·채점 테스트(tests/test_listening.py, tests/test_verify_listening.py)",
                f"사용자 결과: {lis['blind_n_correct'] or '없음'}",
            ],
        ),
        Row(7, "추천 합격", user, ["판정 로직 테스트(tests/test_listening.py)", *hidden]),
        Row(
            8,
            "입력 범위 제외(사유)",
            PASS,
            [
                f"로컬 {inp['files']}개: 포함 {inp['included']} {inp['included_labels']}, "
                f"제외 {inp['excluded']} {inp['excluded_reasons']}, 실패 {inp['failed']}",
                _cab_evidence(v),
            ],
        ),
        Row(
            9,
            "실패 처리",
            PASS,
            [
                "깨진 파일 섞인 배치 테스트(tests/test_runner.py, tests/test_cli.py)",
                f"로컬 실행 추론 실패 {ev['inference_failures']}건(기록·재시도 대상)",
            ],
        ),
        Row(
            10,
            "TONE3000 승인 전 다운로드 0, ≤ 20, ≤ 100/분",
            user,
            ["목 트랜스포트 테스트(tests/test_t3k.py)", "실계정 OAuth·검색·다운로드는 사용자"],
        ),
        Row(11, "골든 없음 안내", PASS, ["GoldenRequired·종료 코드 3 테스트"]),
        _row12(d),
        Row(
            13,
            "청취 기준(IR 고정·기록, Gate 0 원출력)",
            user,
            [
                "IR 미설정 에러·기록 필드 테스트(tests/test_render.py, tests/test_web.py)",
                "기준 IR 확정(#23: 710022/710024/710732 중 69Mars412 GRN)은 사용자",
            ],
        ),
        Row(14, "아키타입 6개 + 추가·수정", PASS, ["시드·추가·수정 테스트(test_archetypes.py)"]),
        Row(
            15,
            "사용 형태(스킬/CLI·HTML·LLM 호출 없음)",
            user,
            [
                "부분 증거: import 허용 목록 일치 테스트(tests/test_imports.py), CLI·서버 테스트",
                "부분 증거: 스킬 `.claude/skills/nam-map/SKILL.md`. 헤드리스 에이전트가 자연어 "
                "요청을 스킬로 받아 `uv run nam-map archetype list`를 실행했다"
                "(2026-11-28 실측, 읽기 전용 명령 1건, 권한 거부 0건)",
                "사용자 몫: MCP 서버 없이 스킬+CLI로 스펙의 '스킬/MCP'를 충족하는지 확인(U11)",
            ],
        ),
        Row(
            16,
            "실행 환경(페달 없이 WSL2)",
            user,
            [
                _last_run(inp, ev["last_measuring_run"]),
                (
                    f"스모크(전 하위 명령, 합성 DI): {d['smoke']['commands']}; 기대한 비0 종료 "
                    f"{d['smoke'].get('expected_nonzero', {})}(골든 없음 3, 자동 검증 미통과 방식의"
                    " 블라인드 생성 거부 1)"
                    if d["smoke"]
                    else "스모크 미실행"
                ),
                "Python 추론 ↔ NeuralAmpModelerCore 일치, TONE3000 실계정은 사용자",
            ],
        ),
    ]


def render(d: dict) -> str:
    rs = rows(d)
    sp, q = d["split"], d["qtech"]
    lines = [
        f"# 1단계 실측 리포트 ({d['generated']})",
        "",
        "집계만 싣는다(모델별 점수·목록·ID 없음). 실측 데이터: `local/`(커밋하지 않음).",
        "",
        "| # | 인수 조건 | 상태 |",
        "|---|---|---|",
        *(f"| {r.no} | {r.title} | {r.status} |" for r in rs),
        "",
        "## 공통 수치",
        "",
        f"- 분할(톤 그룹 hash): 조정용 {sp['calibration']['profiles']}개·"
        f"{sp['calibration']['tones']}톤(최대 톤 비중 {sp['calibration']['largest_tone_share']}),"
        f" 채점용 {sp['scoring']['profiles']}개·{sp['scoring']['tones']}톤"
        f"(최대 톤 비중 {sp['scoring']['largest_tone_share']})",
        f"- Gate 0 판정(라벨/판정): {d['gate0_verdicts']}",
        f"- Q_tech 조정: {q['calibration_profiles']}개·{q['calibration_tones']}톤, 점수 대상 "
        f"{q['scored_profiles']}개, 사분위(0.5 / 1.0 서브모델): {q['quantiles']}",
        f"- validation_esr 보유: {d['inputs']['esr_files']}/{d['inputs']['files']}개(U5: 표시만)",
        "",
        "## 행별 증거",
    ]
    for r in rs:
        lines += ["", f"### {r.no}. {r.title} — {r.status}", "", *(f"- {e}" for e in r.evidence)]
    return "\n".join(lines) + "\n"


def write(store: Store, band_weights: np.ndarray, defects_dir: Path, out: Path) -> str:
    md = render(collect(store, band_weights, defects_dir))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md)
    return md
