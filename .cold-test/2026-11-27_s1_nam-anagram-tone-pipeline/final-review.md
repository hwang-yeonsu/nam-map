# Code Review Report — feature/nam-anagram-tone-pipeline

## Scope & Requirements

- 스코프: main과의 분기점(`d15649a`)부터 HEAD까지 전체 변경. 소스 28개 파일(~5.4k 줄), 스킬 1개, 스크립트 2개.
- 요구사항: `.amplified/2026-11-27_s1_nam-anagram-tone-pipeline.md` → R1~R18 `[PROVIDED]`, I1~I4 `[INFERRED]` (`blind-review.md` §1).
- 기준선: `uv run pytest` 473 passed(325 s). 이 문서는 수정 **전** 상태를 기록한다. 수정 결과는 별도 커밋(`fix: nam-anagram-tone-pipeline qa`)과 하단 "수정 결과"에 있다.

## Requirement Verification Summary

| ID | 요구사항 | 코드 | 테스트 | 판정 |
|---|---|:-:|:-:|---|
| R1 | 입력 범위 제외(사유) | ⚠️ | ⚠️ | amp_cab는 의도적으로 included→Gate 0 `cab`. 리포트에 건수를 싣는다 |
| R2 | 실패 처리·배치 무중단 | ⚠️ | ⚠️ | **미충족**: `OSError`·워커 사망 |
| R3 | Gate 0 층층이 판정 | ✅ | ✅ | 충족 |
| R4 | Gate 0 채점·분할·1회 | ✅ | ✅ | 충족(수치는 사용자 몫) |
| R5 | Q_tech | ✅ | ✅ | 충족 |
| R6 | Q_tech 자동 회귀 | ⚠️ | ⚠️ | 리포트 행 1이 `half`·`n_missing` 무시 |
| R7 | Q_tech 청취 Spearman | ✅ | 👤 | 계산 충족, 청취는 사용자 |
| R8 | 두 매칭 방식 | ✅ | ✅ | 충족 |
| R9 | 추천 상위 5 | ✅ | ✅ | 충족 |
| R10 | 골든 없음 안내 | ✅ | ✅ | 충족 |
| R11 | 아키타입 6개·편집 | ✅ | ✅ | 충족 |
| R12 | 추천 자동 검증 | ✅ | ⚠️ | 코드 충족, 미스 케이스 테스트 없음 |
| R13 | 블라인드 청취 | ⚠️ | ⚠️ | 시행·재생 IR/DI 불일치 미검사, 음량 맞춤 편차 |
| R14 | 추천 합격 | ⚠️ | ⚠️ | 낡은 grade가 통과로 남음 |
| R15 | 청취 기준 IR 기록 | ⚠️ | ⚠️ | 기록 IR ≠ 재생 IR 가능, 상태 경쟁 |
| R16 | TONE3000 | ⚠️ | ⚠️ | 전송 오류가 전체 중단, 5xx 재시도 없음 |
| R17 | 스킬/MCP·HTML·LLM 없음 | ⚠️ | ✅ | MCP 없음(U11 편차) |
| R18 | 페달 없이 WSL2 | ✅ | 👤 | 코드 의존 없음, 실측은 사용자 |

합계(코드 열, 18개): ✅ 10, ⚠️ 8, ❌ 0. R7·R18은 청취·실측 부분이 사용자 몫(👤)이다.

## Key Findings (by severity)

### 🟠 HIGH
- **F1 (B-1, R2)** `read_nam`의 `OSError`와 워커 사망(`BrokenProcessPool`)이 배치·화면·리포트 전체를 중단한다. 테스트 없음.
- **F2 (B-2, P2-1, R16)** 전송 오류(타임아웃·연결)가 `download()` 전체를 중단하고, 5xx는 재시도 없이 즉시 실패한다. 기존 테스트가 5xx 즉시 실패를 *고정*하고 있고(스펙과 반대), 전송 예외를 던지는 목이 없다.

### 🟡 MEDIUM
- **F3 (B-3, R6)** `report._row1`: `half`·`n_missing`을 보지 않고, 근거에 "채점용"을 고정 표기한다.
- **F4 (B-4, R14)** 낡은 블라인드 grade가 새 시행을 만든 뒤에도 "통과"로 남는다.
- **F5 (B-5, R13·R15)** 블라인드 시행 생성 시 IR/DI와 재생 시 IR/DI가 달라도 기록은 옛 값이다. Q_tech 청취(Spearman)도 같은 구조다.
- **F6 (B-6, I1)** `append_listening`(및 `archetypes` 갱신)의 읽기-수정-쓰기 경쟁 → 스레드 서버에서 `blind_grade` 유실 가능.
- **F7 (B-7, I3)** 낡은 골든 처리가 `_hidden_golden`과 `blind_make`에서 다르다(같은 클래스 2회).
- **F8 (B-9, I4)** 점수·특징만 쓰는 호출이 npz 배열 전체(프로파일당 ~1 MB)를 읽는다.
- **F9 (P2-2, R12)** 숨긴 골든 테스트에 미스 케이스가 없다.

### 🔵 LOW
- **F10 (B-8, R1)** 리포트 행 8 근거에 amp_cab(라벨)의 Gate 0 판정 건수가 없다.
- **F11 (B-12, I2, P2-4)** 행 4·8·9·11·14의 근거 문자열이 인용한 테스트 파일의 존재를 확인하는 테스트가 없다.
- **F12 (B-13)** `cli.main`이 `FileNotFoundError` 외 `OSError`를 못 잡음, 웹 `Content-Length` 파싱 실패 시 응답 없이 연결 종료, 아키타입 링크 URL 미인코딩.

## Cross-Phase Analysis

- **Phase 1에서만 발견(독립):** F5(IR/DI 시행·재생 불일치), F7(`blind_make` 낡은 골든), F12 일부(Content-Length, href).
- **Phase 2에서만 발견(테스트·맥락):** P2-1(5xx 즉시 실패를 고정한 테스트), P2-2(미스 케이스 없음), P2-3(전송 예외 목 없음), 이전 리뷰 이후 수정이 성능 항목에 국한됐다는 사실.
- **양쪽에서 확인(높은 확신):** F1·F2·F3·F4·F6·F8·F11. 이전 리뷰(RUN-1, T3K-1, CQ-6, BL-2, CQ-4, PERF-3)도 같은 항목을 올렸고 코드에서 열려 있다.

## Test Health

- 473 tests, 전체 325 s, 전부 통과. 목은 `httpx.MockTransport`(상태 코드만)와 합성 라이브러리. 네트워크 가드 존재(`test_network_guard`).
- 강점: 직접 계산과 값 비교(`test_top5_format…`), 승인 게이트 0요청 단언, 채점 1회 소모, 결함 회귀 무력화 검출, import 허용 목록 동등 비교.
- 약점: 위 §2의 ❌ 칸 — 특히 "실패 클래스"(워커 사망·전송 예외·상태 경쟁·낡은 상태)가 한 번도 테스트에 등장하지 않는다.

## Positive Aspects

- 판정·점수를 저장하지 않고 읽을 때 현재 조정으로 다시 계산 → 라벨·조정 변경이 조용히 낡지 않는 구조.
- Gate 0 채점 세트 1회 소모 장부, 조정/채점 결정적 분할(콘텐츠 해시), 사용자 몫을 "미검증(사용자 필요)"로 정직하게 남기는 리포트.
- `top_high`의 정확 top-k 가지치기(하한/상한), 슬라이딩 윈도 제한기(재시도·갱신 포함), 토큰을 API 호스트에만 보내는 처리, 웹 Host/Origin 검사.

## Action Items (이 세션에서 수정 가능한 닫힌 목록)

| # | 항목 | 방식 | 테스트(먼저 실패) |
|---|---|---|---|
| A1 | F1: `read_nam` `OSError` → `failed`, `evaluate_batch`가 워커 사망을 창 단위 실패로 기록하고 계속 | 수정 | `test_nam_file`, `test_runner`(워커 사망) |
| A2 | F2: 전송 오류·5xx 재시도(스펙) 후 항목만 실패, `NetworkError`; 5xx 즉시 실패를 고정한 기존 테스트 갱신 | 수정 | `test_t3k`(예외 던지는 목) |
| A3 | F3: 행 1 PASS는 `half == "scoring"`·`n_missing == 0`일 때만, 근거는 실제 `half`로 | 수정 | `test_report` |
| A4 | F4+F5: 청취 검증 상태를 입력에 묶는다(시행 파일 지문, IR/DI·표본 IR 일치 검사) | 수정 | `test_verify_listening`, `test_web` |
| A5 | F6: 청취 기록·아키타입 갱신 직렬화(`STATE_LOCK`) | 수정 | `test_listening`(스레드) |
| A6 | F7: 유효 골든 해석을 `recommend`에 하나로 두고 `blind_make`가 같은 것을 쓴다 | 수정 | `test_verify_listening` |
| A7 | F8: `Store.load_scalars`, 점수·특징 호출을 전환 | 수정 | `test_store`, `test_pipeline` |
| A8 | F9: 숨긴 골든 미스 케이스 | 테스트 | `test_recommend` |
| A9 | F10: 행 8에 amp_cab Gate 0 판정 건수 | 수정 | `test_report` |
| A10 | F11: 근거 문자열이 인용한 테스트 파일 존재 확인 | 테스트 | `test_report` |
| A11 | F12: CLI `OSError`, 웹 `Content-Length`·href | 수정 | `test_cli`, `test_web` |

종료 조건: A1~A11 반영 후 `uv run pytest` 전체 통과, `ruff check`·`ruff format` 통과, `git status` 깨끗함. 같은 클래스는 공통 뿌리로 고친다: **(가) 실패가 항목 단위로 격리되지 않음**(F1·F2·F12 → 항목 실패 기록), **(나) 파생 검증 상태가 입력 변화에 묶이지 않음**(F3·F4·F5·F7 → 입력 지문/일치 검사), **(다) 상태 파일 RMW**(F6).

## 미검증(사용자 필요) / 수용된 편차 — 이 세션에서 닫지 않는다

| 항목 | 사유 |
|---|---|
| 사람 청취 전부(골든 지정, Q_tech Spearman ≥ 0.6, 블라인드 7/10, Gate 0 확인 필요 항목) | 에이전트가 할 수 없다. 리포트는 "미검증(사용자 필요)" 유지 |
| TONE3000 실계정 OAuth·검색·다운로드, 실제 풀리그 약 50개 채점 | 약관상 이 세션에서 받지 않는다 |
| 기준 IR 확정(#23: 710022/710024/710732 중 69Mars412 GRN) | 로컬 자료에 매핑이 없다 |
| Python 추론 ↔ NeuralAmpModelerCore 출력 일치 | 페달/코어 없이 확인 불가 |
| **B-10** 피크 > 1이면 음량 맞춤이 깨지는 `render` 동작 | `test_render`가 의도로 고정. 맞춤 우선(클리핑 허용)이냐 무왜곡 우선이냐는 사용자 결정 |
| **B-11** `search`에 A2 필터 없음, 후보 20개 절단, 아키타입당 20개를 후보 파일 단위로만 강제 | 플랜 §3.8이 명시한 설계(A2 필터 미확인, 받은 뒤 로컬 판정). 사용자가 검색 결과를 승인하는 게이트가 있다 |
| **I-1** `t3k approve`에 사람 확인 절차 없음(에이전트가 승인·다운로드를 연달아 호출 가능) | 엔진은 "승인 기록 없는 다운로드"만 막는다. SKILL.md 지침에 의존 — 대화형 확인 도입 여부는 사용자 결정 |
| **I-4** MCP 서버 없음 | 리포트가 U11로 명시한 편차(사용자 확인 대상) |
| **B-14** 거의 상수인 특징열 z-score 증폭 | 측정 수식 변경은 `ENGINE_VERSION` 올림과 428개 재측정을 요구 |
| **I-2** `models.Approval` 등 미사용 모델, `nam_file.py` 낡은 주석 | 지침상 무관한 죽은 코드는 지우지 않고 언급만 |
| 이전 리뷰의 구조·스타일 항목(ARCH-1 모듈 분리, BP-*, SEC-4 헤더, UI-1, PERF-7~9, SEC-10 로그인 타임아웃 등) | 요구사항·테스트 매트릭스 밖. 이 라운드의 종료 조건 밖이므로 추적 이슈로 이월 |

## 수정 결과 (커밋 `fix: nam-anagram-tone-pipeline qa`)

모든 Action Item을 TDD(실패 테스트 25건을 먼저 확인 → 수정 → green)로 반영했다.

| # | 반영 내용 |
|---|---|
| A1 | `read_nam`: `OSError` → `failed("읽기 실패: …")`(ID는 경로 해시). `evaluate_batch`: 워커 수만큼만 제출하고, 풀이 깨지면(`BrokenExecutor`) 그 창만 `failed("워커 비정상 종료…")`로 기록한 뒤 새 풀에서 이어간다. 결과 pickle 실패 등 그 밖의 `Future` 예외도 그 파일만 실패. 평가 기록(`inference_failures`)이 새 사유 접두사도 남긴다 |
| A2 | `T3kClient.get`: 5xx·전송 오류를 `RETRY_BACKOFF_S × 2^n`로 최대 3회 재시도(요청마다 제한기 통과), 계속되면 `NetworkError`(URL 없이 예외 종류만). `_download_tone`은 `NetworkError`도 그 항목만 실패로 기록. 5xx 즉시 실패를 고정했던 기존 테스트 케이스는 스펙에 맞춰 새 테스트로 교체 |
| A3 | 행 1: `half == "scoring"` ∧ `n_missing == 0`일 때만 PASS, 근거는 실제 절반 이름과 "합격 근거 아님" 사유 |
| A4 | 블라인드 채점 기록에 시행 파일 지문(`trials_sha256`)을 묶고 추천 검증(`_blind_passes`)은 현재 시행의 채점만 쓴다. `blind_answer`·`blind_grade`·웹 재생은 시행 생성 때의 기준 IR·DI와 같을 때만 허용. Q_tech 표본에 IR sha256을 기록하고 Spearman 채점·웹 재생이 일치를 확인 |
| A5 | `STATE_LOCK`(RLock)으로 `append_listening`과 아키타입 갱신(add/edit/set_golden/remove_golden)을 직렬화 |
| A6 | `recommend.usable_goldens`를 `_hidden_golden`과 `blind_make`가 공유 |
| A7 | `Store.load_scalars` 추가, `rank_measurement`·`qtech_scores`·`defect_rates`를 전환 |
| A8 | 숨긴 골든 미스 케이스 테스트(기존 코드가 이미 충족 — 단언만 추가) |
| A9 | 행 8 근거에 `amp_cab 라벨 N개: Gate 0 판정 {...}` 추가, 추적 중인 `reports/2026-11-28_phase1-measurement.md` 재생성(집계 한 줄 추가, 행 1~16 상태 변화 없음) |
| A10 | 리포트가 인용한 테스트 파일이 존재하는지 확인하는 메타 테스트 |
| A11 | `cli.main`이 `OSError` 처리, 웹 `Content-Length` 오류는 400, 아키타입 링크 URL 인코딩 |

같은 클래스의 공통 뿌리: (가) 항목 단위 실패 격리 — A1·A2·A11, (나) 파생 검증 상태를 입력에 묶기 — A3·A4·A6, (다) 상태 RMW 직렬화 — A5.
