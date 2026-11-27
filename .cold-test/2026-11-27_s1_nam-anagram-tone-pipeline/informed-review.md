# Phase 2 — Informed Review (요구사항 × 테스트 매트릭스)

> 열람 범위: 소스 + `tests/` + `git log` + 이전 리뷰(`.dynamic-review/review-report.md`) + 플랜(`.omc/plans/...-plan.md` §3.8·§5) + Phase 1 결과.
> 기준선: `uv run pytest` **473 passed (325 s)**, 수정 전 상태. 테스트는 합성 라이브러리(`pipeline_fixtures.build_library`, 가짜 원시 측정값)와 `httpx.MockTransport`를 쓴다. 문서에는 `local/` 의 모델별 값을 싣지 않는다.

## 1. ① 요구사항별 코드 충족 vs 테스트 검증

범례: 코드 ✅충족 / ⚠️부분 / ❌없음, 테스트 ✅(실패 가능한 단언) / ⚠️(일부·약함) / ❌없음 / 👤(사용자 몫).

| ID | 요구사항 | 코드 | 테스트 | 테스트가 덮는 것 / 못 덮는 것 |
|---|---|:-:|:-:|---|
| R1 | A2·앰프 전용·48 kHz만 점수, 나머지 "제외(사유)" | ⚠️ | ⚠️ | ✅ `test_nam_file::test_admission_rules`, `test_runner::test_evaluate_batch_judges_every_file…`(A1·44.1k·pedal·studio·gear_type 없음). ❌ **amp_cab가 리포트에서 어떻게 "제외"로 나오는지**는 단언이 없다 — `test_runner`는 오히려 `Admission.included("amp_cab")`를 고정한다(설계 의도: Gate 0 채점용 측정 대상) |
| R2 | 읽을 수 없는/미지원 파일 "실패(사유)", 배치 중단 없음 | ⚠️ | ⚠️ | ✅ 깨진 JSON·빈 파일·빈 submodels·추론 실패(`test_runner`), CLI 혼합 배치(`test_cli`). ❌ **`OSError` 입력, 워커 사망(`BrokenProcessPool`) 테스트 없음** → B-1이 안 막힘 |
| R3 | Gate 0 층층이 판정, 확인 필요는 점수·순위·톤 맵 제외 | ✅ | ✅ | `test_gate0::test_judge_layers`, `test_pipeline::test_user_gate0_decision_resolves_only_needs_review`·`test_qtech_scores_recompute_and_only_gate0_pass`, `test_recommend::test_library_is_gate0_pass…`, `test_web::test_gate0_decision_post` |
| R4 | Gate 0 채점: 이진 단일 임계값·결정적 분할·1회 소모 | ✅ | ✅ | `test_split`, `test_gate0::test_score_once_records_and_guards`, `test_verify::test_gate0_score_once_then_rethreshold_errors`·`test_gate0_rehearsal_…`. (이전 리뷰 TEST-1: 분할 규칙 테스트가 공식을 복제 — 이 라운드 비범위) |
| R5 | Q_tech 가중 기하평균, 0~100, 원출력 | ✅ | ✅ | `test_qtech`, `test_models` |
| R6 | Q_tech 자동 회귀 ≥ 95% | ⚠️ | ⚠️ | ✅ `test_measure::test_full_qtech_regression_rate_at_least_95`·`test_neutralizing_target_metric_drops_regression_below_95`(무력화 검출), `test_verify::test_defect_rates_missing_results_counted`. ⚠️ `test_report::test_row1_status_follows_defect_regression`는 **`regression_overall`만** 바꾼다(`_full_rates`가 `n_missing=0`·`half="scoring"`로 고정) → **B-3이 안 막힘** |
| R7 | Q_tech 청취 Spearman ≥ 0.6 | ✅ | 👤 | 표본·상관 계산 ✅(`test_listening`, `test_verify_listening::test_qtech_sample_and_spearman`). ≥ 0.6 판정과 청취는 사용자 |
| R8 | 두 방식(96D·72D), dB 특징 | ✅ | ✅ | `test_features`, `test_matching` |
| R9 | 방식별 상위 5, 후보 풀 = 전체 − 골든, Q_tech·분해·ΔEQ | ✅ | ✅ | `test_recommend::test_top5_format_and_values_match_direct_computation`(직접 계산과 비교) |
| R10 | 골든 없음 → 추천 없이 안내 | ✅ | ✅ | `test_recommend::test_no_golden…`, `test_cli_commands::test_recommend_without_golden_exits_3`, `test_web::test_golden_and_recommend_pages`(409) |
| R11 | 아키타입 6개 + 추가·수정·골든 | ✅ | ✅ | `test_archetypes` |
| R12 | 추천 자동 검증(숨긴 골든 ≥ 70%, 시행 < 10 판정 불가) | ✅ | ⚠️ | ✅ 판정 경계(0.7/0.69/9회/0회, `test_listening::test_recommendation_verdict`), 낡은 골든(`test_recommend::test_golden_that_left_library…`). ⚠️ `test_hidden_golden_leave_one_out_counts`는 `hits == n`만 단언 — **항상 "적중"을 세는 구현도 통과**한다(미스 케이스 없음, 이전 리뷰 TEST-3 미해소) |
| R13 | 블라인드 3지선다, 대조 풀 상위 5 밖, 골든 제외, 기준 IR·같은 DI·음량 맞춤 | ⚠️ | ⚠️ | ✅ 시행 구성(`test_listening::test_trials_*`), 이름·hash 숨김(`test_web::test_blind_flow…`), 채점 경계. ⚠️ 음량 맞춤은 `test_render::test_peak_over_full_scale_is_scaled_down_and_recorded`가 "깨져도 기록만" 동작을 **의도로 고정**. ❌ 시행 생성 IR/DI와 재생 IR/DI 일치 단언 없음 |
| R14 | 추천 합격 = 자동 ∧ 청취, 미통과 표시 | ⚠️ | ⚠️ | ✅ `recommendation_verdict`, `test_verify_listening::test_blind_make_and_grade_records`(grade 뒤 "통과"). ❌ **시행을 다시 만든 뒤 이전 grade가 무효화되는지 테스트 없음**(코드도 무효화 안 함) → B-4 |
| R15 | 모든 재생 고정 IR 하나, 결과마다 IR 기록 | ⚠️ | ⚠️ | ✅ play·gate0 결정·골든·grade의 `ir_sha256` 기록(`test_web`, `test_archetypes`, `test_listening`), IR 변경 뒤 render 에러(`test_render::test_render_errors_when_ir_changed_after_setting`). ❌ 시행·표본 생성 후 IR 교체 시나리오 → B-5 |
| R16 | TONE3000: 승인 전 0, ≤ 20, ≤ 100/분, 오류는 재시도 후 항목만 실패 | ⚠️ | ⚠️ | ✅ 승인·해시·범위 밖 ID(`test_t3k` 0요청 단언), 슬라이딩 윈도 300요청, 429/401/403/302/형식 오류, 토큰 호스트. ❌ **전송 오류(타임아웃·연결)를 던지는 목 없음** — `httpx.MockTransport` 목이 상태 코드만 돌려주고 예외를 던지지 않는다(CLAUDE.md §4.5 실패 의미 불일치). ⚠️ `test_other_failures_fail_only_that_item`이 **`500` → 재시도 없이 즉시 실패(`sleeps == []`)를 고정** — 스펙("오류는 대기 후 재시도")과 반대 방향 |
| R17 | 스킬/MCP + 로컬 HTML, LLM 호출 없음 | ⚠️ | ✅ | `test_imports`(import 허용 목록 **동등** 비교 → 새 서드파티 import 시 실패), `test_report::test_skill_is_placed…`, CLI·웹 테스트. MCP 부재는 U11 편차(테스트 대상 아님) |
| R18 | 페달 없이 WSL2 | ✅ | 👤 | 스모크는 `scripts/smoke_m7.py`(테스트 스위트 밖) |
| I1 | 청취 기록 유실 없음 | ⚠️ | ❌ | 동시성 테스트 없음. (`test_recommend`의 동시성 테스트는 hidden-golden 캐시 전용) |
| I2 | 리포트 상태 정직성 | ⚠️ | ⚠️ | 행 15·1·12 상태 테스트 ✅. 행 4·8·9·11·14는 상수 PASS이고 근거 문자열이 인용한 **테스트 파일이 실제로 있는지**를 확인하는 테스트가 없다 |
| I3 | 낡은 골든 일관성 | ⚠️ | ⚠️ | `recommend`·`hidden`은 ✅, **`blind_make` ❌** |
| I4 | 반복 호출 I/O | ⚠️ | ❌ | 카탈로그 재파싱 방지 테스트는 있다(`test_pipeline::test_list_profiles_does_not_reread…`). npz 배열 로드 회피 테스트 없음 |

**요약.** 코드·테스트가 모두 충족한 요구사항은 R3·R4·R5·R8·R9·R10·R11·R17이다. "코드 충족·테스트 약함/없음" 칸은 R12(미스 케이스 없음)와 I4(스칼라 전용 로드)다. "코드도 부분·테스트도 빈틈" 칸은 R2·R6·R13~R16·I1~I3이다. `final-review.md`의 작업 목록은 이 칸들에서 나왔다.

## 2. ② Phase 1 발견 × "테스트가 막아주는가"

| Phase 1 발견 | 테스트가 막나 | 판정 |
|---|:-:|---|
| B-1 배치 중단(`OSError`·`BrokenProcessPool`) | ❌ | 🔴 Test Gap + 결함 |
| B-2 전송 오류·5xx | ❌ (5xx는 반대로 고정) | 🔴 Test Gap + 결함, 기존 테스트 1건 수정 필요 |
| B-3 행 1이 `half`·`n_missing` 무시 | ❌ | 🟠 Test Gap + 결함 |
| B-4 낡은 블라인드 grade 유지 | ❌ | 🟠 Test Gap + 결함 |
| B-5 시행 IR/DI ≠ 재생 IR/DI | ❌ | 🟠 Test Gap + 결함 |
| B-6 `listening.json` RMW 경쟁 | ❌ | 🟠 Test Gap + 결함 |
| B-7 `blind_make` 낡은 골든 | ❌(`recommend`·`hidden`은 ✅) | 🟠 Test Gap + 결함(같은 클래스 2회 → 공통 헬퍼) |
| B-8 amp_cab "제외(사유)" | ❌ | 🟡 설계 의도로 확인(`test_runner`가 included 고정). 리포트 노출만 부족 |
| B-9 npz 전체 로드 | ❌ | 🟡 Test Gap(성능) |
| B-10 피크 초과 시 음량 맞춤 깨짐 | 의도로 고정 | 🟡 수용된 편차 — 사용자 판단(§6) |
| B-11 A2 필터 없음·20개 절단 | 의도로 고정(`test_make_candidates_truncates_to_max`, 플랜 §3.8) | ⚪ 수용된 편차 |
| B-12 상수 PASS 행 | ⚠️ | 🔵 메타 테스트로 보강 |
| B-13 CLI `OSError`, 웹 Content-Length·href | ❌ | 🔵 Test Gap + 결함 |
| B-14 거의 상수인 특징열 | ❌ | 🔵 기록만(측정 수식 변경은 `ENGINE_VERSION` 재측정 필요) |

## 3. 테스트 품질

- **단언 구체성:** 대체로 정확한 값 비교다. 예외는 `test_hidden_golden_leave_one_out_counts`(적중만).
- **목 충실도(§4.5):**
  - `test_t3k`는 실제 API의 *상태 코드* 의미는 따르지만 **전송 예외를 던지지 않는다**. 실제 `httpx`는 타임아웃·연결 실패를 응답이 아니라 예외로 낸다 → 이 클래스의 실패가 테스트에 한 번도 나타나지 않았다.
  - `test_verify_listening::_fake_hidden`은 `dropped_goldens` 필드가 없는 가짜 결과를 돌려주고 `spec=`이 없다(시그니처 불일치가 조용히 통과). 현재 소비자는 그 키를 읽지 않아 영향 없음.
- **안전 속성의 falsifiable 테스트:** 승인 게이트(0요청 단언), 채점 1회 소모, 결함 회귀 무력화 검출은 갖췄다. 반면 "블라인드 통과가 현재 시행에 대한 것이다"·"청취 IR 기록이 실제 재생 IR이다"에는 그 속성을 없애면 실패하는 테스트가 없다.
- **격리:** `module` 스코프 `lib` 픽스처(`test_recommend`, `test_report`)가 상태를 바꾸는 테스트에서 `try/finally`로 되돌린다. 순서 의존 위험은 낮다.
- **속도:** 전체 325 s. 대부분 `test_measure`·`test_pipeline`의 실제 추론/조정 픽스처 비용이다. 이 라운드는 합성 라이브러리 기반의 빠른 테스트만 추가한다.

## 4. 커밋·이전 리뷰 대조

- 브랜치 커밋 메시지는 변경 내용과 일치한다(예: `fix: stop re-reading the .nam library and re-running hidden-golden on every call` ↔ `pipeline._CATALOG`, `recommend._HIDDEN_CACHE`).
- **이전 리뷰(`.dynamic-review/review-report.md`) 이후 수정 커밋은 2개**(`097e7bb`, `1998668`)이고 둘 다 성능·캐시·상수열 문제(CQ-5, PERF-2)만 닫았다. 같은 리뷰가 Medium으로 올린 RUN-1(워커 사망), T3K-1(전송 오류), CQ-4(상태 RMW), CQ-6(상수 PASS), BL-2(낡은 grade), PERF-3(스칼라 로드)는 **코드에서 그대로 열려 있다**(Phase 1이 소스만 보고 독립 재발견). 즉 "리뷰→수정" 라운드가 요구사항 ×코드 대조에서 끝나고, 그 항목들에 대한 테스트가 한 번도 쓰이지 않았다는 이 슬롯의 전제가 확인됐다.
- `git log`의 "docs: mark skill row as user-dependent and flag preliminary misses in the report"는 리포트 정직성 면에서 올바른 방향이다(사용자 몫 행을 PASS로 주장하지 않음). 이번 발견 B-3은 그 정직성이 *측정된 행*(행 1)에서 입력 범위를 가리지 않는 경우다.

## 5. Phase 2에서만 나온 발견

- **P2-1 🟠** `test_t3k::test_other_failures_fail_only_that_item[500]`가 스펙과 반대되는 동작(5xx 즉시 실패)을 고정한다. 스펙이 SSOT이므로(`CLAUDE.md`) 테스트를 스펙에 맞춰 바꾼다.
- **P2-2 🟡** 숨긴 골든 미스 케이스 없음(위 R12).
- **P2-3 🟡** 전송 예외를 던지는 목 없음(위 R16).
- **P2-4 ⚪** 리포트 행 4·8·9·11·14의 근거 문자열이 인용한 테스트 파일의 존재를 확인하는 테스트 없음(현재는 모두 존재함을 수동 확인).
