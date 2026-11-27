# Phase 1 — Blind Review

> 열람 범위: `src/nam_map/*.py`, `.claude/skills/nam-map/SKILL.md`(소스 성격의 에이전트 지침), 요구사항 스펙(`@path`). 테스트·커밋 메시지·git log·README·이전 리뷰 문서는 열지 않았다.
> 라인 번호는 HEAD 기준 `src/nam_map/` 상대 경로다.

## 1. 요구사항 체크포인트

스펙에서 분해한 것은 `[PROVIDED]`, 코드 신호에서만 추론한 것은 `[INFERRED]`.

| ID | 출처 | 요구사항 | 상태 | 근거 / 격차 |
|---|---|---|---|---|
| R1 | [PROVIDED] 입력 범위 | A2·앰프 전용·48 kHz만 점수. A1·페달·amp-cab·48 kHz 외는 점수 없이 "제외(사유)" | ⚠️ PARTIAL | `nam_file.py:70-78,109-113`: A1·SR·페달은 `excluded(사유)`. **amp_cab 라벨은 `Admission.included("amp_cab")`** — admission 수준에서는 "제외"가 아니고 Gate 0 이후에야 `cab` 판정으로 빠진다. 리포트(`report.py` 행 8)는 `excluded_reasons`에 amp_cab을 싣지 않는다 |
| R2 | [PROVIDED] 실패 처리 | 읽을 수 없는/지원 안 하는 파일은 "실패(사유)", 배치는 중단 없이 끝남 | ⚠️ PARTIAL | `runner.py:60-63`이 추론 예외는 사유로 바꾼다. 그러나 `read_nam`(`nam_file.py:54` `read_bytes`)은 무방비 → `PermissionError`/`IsADirectoryError`가 `evaluate_batch`(`runner.py:83`)와 `list_profiles`를 통째로 중단. 워커 비정상 종료(`BrokenProcessPool`)는 `fut.result()`(`runner.py:105`)에서 전파돼 배치 중단 |
| R3 | [PROVIDED] Gate 0 층층이 | 라벨 → 신호 규칙(원출력) → 엇갈림·경계는 "확인 필요", 사용자 결정 전 점수·순위·톤 맵에서 제외 | ✅ FULFILLED | `gate0.judge`(`gate0.py:76-86`), `pipeline.gate0_judgments`/`qtech_scores`(`pipeline.py:326-393`)는 `pass`만 점수화. 측정은 S2 버스트 원출력(`measure.py:49-50`, 이득 무관) |
| R4 | [PROVIDED] Gate 0 채점 | 이진 단일 임계값, 조정/채점 결정적 분할(조정 전 고정), 임계값은 합성 양성+조정용 앰프 전용으로만, 채점 세트 1회 소모 | ✅ FULFILLED (수치는 사용자 몫) | `split.split_of`(content 해시 기반), `gate0.calibrate`는 조정용만, `gate0.score_once`가 다른 임계값으로의 재채점을 `ScoringSetConsumed`로 차단 |
| R5 | [PROVIDED] Q_tech | 원출력 기반, 가중 기하평균, 0~100 | ✅ FULFILLED | `qtech.score`(`qtech.py:125-136`), `QtechResult`/`Field(ge=0, le=100)`. E_meta 제외는 코드 주석 U5로 명시(스펙 #12 열린 질문과 정합) |
| R6 | [PROVIDED] Q_tech 자동 회귀 ≥95% | 결함(에일리어싱·링잉·게이트 끊김) 변형이 원본보다 낮은 Q_tech 비율 | ⚠️ PARTIAL | 결함 3종 × 강도 3(`defects.py`), `verify.defect_rates`의 엄격 부등호 ✅. 그러나 리포트 판정 `report._row1`(`report.py:153-173`)은 `half`·`n_missing`을 무시하고 근거 문자열에 "채점용"을 고정 표기 |
| R7 | [PROVIDED] Q_tech 청취 Spearman ≥ 0.6 | 범위 전체 10~20개 청취 순위상관 | 🔍 UNCLEAR → 사용자 몫 | 표본(5분위×3=15)·Spearman 계산(`listening.py:144-178`, `verify.py:341-353`) ✅. ≥0.6 합격 판정 함수는 없고 리포트는 값만 표시 |
| R8 | [PROVIDED] 두 매칭 방식 | 고차원(96D)과 기준선(72D), dB 특징, 나란히 | ✅ FULFILLED | `features.py`, `matching.Space.baseline/high`, `recommend.METHODS` |
| R9 | [PROVIDED] 추천 | 방식별 상위 5, 후보 풀 = 전체 라이브러리 − 기준 골든, Q_tech·거리 분해·ΔEQ | ✅ FULFILLED | `recommend.recommend`, `models.Recommendation`. `top_high`의 하한/상한 가지치기는 `0 ≤ d_post ≤ d_pre`로 정확(`least_squares` 비증가 비용) |
| R10 | [PROVIDED] 골든 없음 | 추천 없이 "골든 캡처 지정 필요" | ✅ FULFILLED | `recommend.GoldenRequired` → CLI 종료 코드 3(`cli.py:324-326`), 웹 409 |
| R11 | [PROVIDED] 아키타입 | 6개 시드 + 추가·수정·골든 지정 | ✅ FULFILLED | `archetypes.py` 시드 6, `add/edit/set_golden/remove_golden`. 골든은 Gate 0 pass 프로파일만 |
| R12 | [PROVIDED] 추천 자동 검증 | 숨긴 골든 상위 5위 ≥ 70%, 시행 < 10이면 판정 불가, 골든 1개 아키타입 제외 | ✅ FULFILLED | `recommend._hidden_golden`, `listening.recommendation_verdict`(`AUTO_MIN_TRIALS`, `AUTO_MIN_RATE`) |
| R13 | [PROVIDED] 블라인드 청취 | 3지선다 10회 7회, 대조 = 상위 5위 밖, 골든 제외, 기준 IR·같은 DI·음량 맞춤·이름·순서 숨김 | ⚠️ PARTIAL | `listening.make_blind_trials`(대조 `pool[TOP_K:]`, 골든 제외, 섞기) ✅. 음량 맞춤: `render.py:147-151`이 피크 > 1이면 전체를 줄여 −18 LUFS 맞춤이 깨지고 기록(`peak_reduction_db`)만 남는다. 시행 생성 시점의 IR/DI가 재생 시점에 바뀌었는지 검사 없음(R15) |
| R14 | [PROVIDED] 추천 합격 | 자동 ∧ 청취, 하나 이상 방식. 미통과는 "검증 미통과" 표시 | ⚠️ PARTIAL | `recommendation_verdict` 논리 ✅. 그러나 청취 결과 `recommend._blind_passes`(`recommend.py:180-186`)는 방식별 **마지막 grade**를 영구 사용 — `verify.blind_make`로 시행을 새로 만들어도 이전 통과가 유지됨 |
| R15 | [PROVIDED] 청취 기준 | 모든 재생이 고정 기준 IR 하나, 결과마다 사용한 IR 기록 | ⚠️ PARTIAL | 골든 지정·play·gate0 결정은 현재 IR sha 기록 ✅. `BlindGrade.ir_sha256`은 **시행 생성 시** IR(`verify.py:264`)인데 재생(`web.py:203` → `render.render`)은 **현재 설정** IR을 쓴다 — 중간에 `set-reference-ir`로 바꾸면 기록이 거짓이 된다. `qtech_spearman`도 채점 시점 IR을 기록 |
| R16 | [PROVIDED] TONE3000 | 승인 전 다운로드 0, ≤ 20/아키타입, ≤ 100/분, 오류는 대기 후 재시도·계속 실패하면 그 항목만 실패 | ⚠️ PARTIAL | 승인 게이트(`t3k.download` 해시 검사가 요청보다 먼저) ✅, 슬라이딩 윈도 90/분 ✅(모든 요청·재시도·갱신이 같은 제한기). **재시도는 429만**(`t3k.py:319`), 5xx·전송 오류는 재시도 없음. `_download_tone`(`t3k.py:397-406`)은 `StatusError`/`ResponseError`만 잡아 `httpx` 타임아웃·연결 오류가 **전체 다운로드를 중단**. 검색은 스펙의 A2 필터 없음(`t3k.py:343-348`, 주석으로 의도 명시). ≤20은 후보 파일 단위 — 같은 아키타입에 후보 파일을 여러 개 승인하면 초과 가능 |
| R17 | [PROVIDED] 사용 형태 | 에이전트 스킬/MCP + 로컬 HTML, 엔진은 LLM 호출 없음 | ⚠️ PARTIAL | 스킬 + CLI + 로컬 HTML ✅, LLM 호출 없음. **MCP 서버 없음**(리포트가 U11로 편차를 명시) |
| R18 | [PROVIDED] 실행 환경 | 페달 없이 WSL2에서 전 기능 | 🔍 UNCLEAR | 코드상 페달 의존 없음. 실제 실측은 코드로 확인 불가 |
| I1 | [INFERRED] 청취 기록 무결성 | `listening.json`에 쌓이는 기록이 유실·오염되지 않는다 | ⚠️ PARTIAL | `append_listening`(`listening.py:215-224`)은 잠금 없는 읽기-수정-쓰기. `ThreadingHTTPServer`에서 `play` 기록과 `blind_grade` 기록이 겹치면 grade가 유실될 수 있다 |
| I2 | [INFERRED] 리포트 상태 정직성 | 상태(통과/미통과/미검증)는 측정에서 나온다 | ⚠️ PARTIAL | 행 4·8·9·11·14·15는 `PASS` 상수(`report.py:280-345`) |
| I3 | [INFERRED] 낡은 골든 허용 일관성 | 라이브러리에서 빠진 골든이 무관한 아키타입의 작업을 막지 않는다 | ⚠️ PARTIAL | `_hidden_golden`은 낡은 골든을 빼고 계속(`recommend.py:144-146`), `verify.blind_make`는 모든 아키타입 골든에 `lb.index`를 호출해 하나만 낡아도 예외(`verify.py:270`) |
| I4 | [INFERRED] 반복 호출 비용 | 웹·리포트 반복 호출에서 불필요한 I/O 없음 | ⚠️ PARTIAL | `store.load_result`는 항상 npz 전체를 읽는데(`store.py:91-92`) 점수·특징만 쓰는 호출(`pipeline.qtech_scores`·`rank_measurement`·`recommend.load_library`)도 이를 쓴다. S2 원출력 배열(프로파일당 ~1 MB)을 매 요청마다 읽는다 |

## 2. 발견 사항 (심각도순)

### 🟠 HIGH

**B-1. 배치가 불가시 파일·워커 사망에 중단된다 (R2)**
- `nam_file.read_nam`의 `path.read_bytes()`는 `OSError`를 잡지 않는다. `evaluate_batch`는 `read_nam`을 루프에서 직접 호출하고, `list_profiles`(웹·리포트·모든 읽기 경로)도 마찬가지다. 권한 없는 파일 하나, 또는 `*.nam` 이름의 디렉터리(`rglob`이 디렉터리도 돌려준다) 하나가 평가·화면·리포트 전부를 막는다.
- `_measure_one`은 `Exception`만 사유로 바꾼다. OOM·세그폴트로 워커 프로세스가 죽으면 `ProcessPoolExecutor`가 `BrokenProcessPool`을 던지고, `fut.result()`가 이를 전파해 남은 파일 전체가 미측정인 채 배치가 중단된다. 스펙은 "읽을 수 없거나 지원하지 않는 파일은 실패(사유)로 기록, 배치는 실패로 멈추지 않는다".
- 위험: 수 시간짜리 배치가 파일 하나 때문에 중단.

**B-2. TONE3000 항목 실패가 전체를 중단하고 5xx를 재시도하지 않는다 (R16)**
- `T3kClient.get`은 429만 재시도(`MAX_429_RETRIES`). 500/502/503, `httpx.TimeoutException`, `httpx.ConnectError`는 재시도 없이 그대로 전파된다.
- `_download_tone`은 `StatusError`/`ResponseError`만 잡는다. 전송 오류는 `download()` 리스트 컴프리헨션을 뚫고 나가 이미 받은 톤의 결과 목록(`ItemResult`)조차 돌려주지 못한다. 스펙: "오류는 대기 후 재시도하고, 계속 실패하면 그 항목만 실패 처리".

### 🟡 MEDIUM

**B-3. 리포트 행 1이 부분·잘못된 절반 데이터로도 PASS (R6)** — `report._row1`: `ok = regression_overall >= 0.95`만 본다. `defect_rates`가 이미 돌려주는 `half`(조정용도 가능)와 `n_missing`(누락 프로파일)을 무시하고, 근거 문자열은 `"채점용 앰프 전용 Gate 0 pass ..."`로 고정이다. 조정용 절반으로 돌렸거나 3개만 측정돼도 "통과" + "채점용"이라고 쓴다.

**B-4. 블라인드 통과가 시행을 새로 만들어도 유지된다 (R14)** — `_blind_passes`는 `blind_grade` 기록 중 방식별 마지막 값을 쓴다. `blind_make`는 답 파일만 지우고 기존 grade는 그대로다. 골든이나 시행을 새로 만든 뒤에도 이전 시행의 "통과"가 `recommend`의 검증 상태로 계속 나가서, 듣지 않은 시행이 합격으로 표시된다.

**B-5. 청취 기록의 IR/DI가 실제 재생과 어긋날 수 있다 (R15, R13)** — `blind_make`가 `BlindTrialSet.ir_sha256/di_sha256`를 고정하지만, `web._wav`는 `render.render`로 **현재 설정** IR·DI를 쓴다. `blind_answer`·`blind_audio` 어디에도 둘이 같은지 검사가 없다. 시행 도중 `set-reference-ir`/`set-di`를 바꾸면 기록은 옛 IR, 소리는 새 IR이다. `qtech_spearman`은 아예 채점 시점 IR을 기록한다(표본에는 IR 정보가 없다).

**B-6. `listening.json` 읽기-수정-쓰기 경쟁 (I1)** — `append_listening`은 `read_state`로 읽고 목록을 만들어 `write_state`로 통째로 쓴다. 파일 쓰기는 원자적이지만 두 스레드의 RMW는 서로의 항목을 덮어쓴다. `ThreadingHTTPServer`는 오디오 요청(`play` 기록)과 `blind_post`(`blind_grade` 기록)를 동시에 처리할 수 있어, 마지막 grade가 유실되면 추천 검증이 "미검증"으로 되돌아간다.

**B-7. 낡은 골든 처리 불일치 (I3)** — `_hidden_golden`은 낡은 골든을 시행에서 빼고 개수를 남긴다("낡은 골든이 다른 아키타입 검증을 멈추지 않게"). 같은 이유가 적용되는 `verify.blind_make`는 모든 아키타입의 골든에 `lb.index`를 호출해 하나만 낡아도 `ValueError`를 던진다. 같은 클래스의 결함이 두 곳이다 — 개별 패치가 아니라 하나의 "유효 골든" 해석을 공유해야 한다.

**B-8. amp_cab가 "제외(사유)"로 나타나지 않는다 (R1)** — `read_nam`은 `amp_cab`를 INCLUDED로 판정한다(Gate 0 채점에 쓰려는 설계로 보인다). 이후 Gate 0이 `cab`로 막지만, 웹 순위표는 status 열에 "included"를 쓰고, 리포트 `excluded_reasons`에도 amp_cab은 없다. 스펙의 문장("amp-cab ... 점수 없이 제외(사유)로 리포트에 나온다")과 구현 사이에 설명되지 않은 틈이 있다. 사실이 UNCLEAR라 Phase 2에서 테스트·설계 기록으로 확인한다.

**B-9. 점수만 쓰는 호출이 배열까지 읽는다 (I4)** — `load_result` → `{k: z[k] for k in z.files}`로 npz 전체를 올린다. 428개 × S2 원출력(5 s × 48 kHz float32 ≈ 1 MB) = 요청당 수백 MB를 `qtech_scores`·`rank_measurement`·`load_library`·`report.collect`가 읽는다. 이전 수정이 `.nam`·hidden-golden 재계산은 막았지만 이 I/O는 남아 있다. 정확성 문제는 아니다.

**B-10. 음량 맞춤이 피크 초과 시 조용히 깨진다 (R13)** — `render`는 피크 > 1이면 전체를 나눠 LUFS 목표를 잃는다. 기록(`peak_reduction_db`)은 남지만 블라인드 시행 생성·웹 어디에서도 이를 소비하거나 경고하지 않아, 보기 간 음량 차이가 청취 결과(더 큰 소리를 "닮았다"로 고르는 경향)를 오염시킬 수 있다. 출력은 FLOAT WAV라 1.0 초과 자체는 파일에 저장 가능하다.

### 🔵 LOW

**B-11. TONE3000 후보 수·검색 조건 (R16)** — (a) `t3k.search`는 스펙이 명시한 A2 조건을 보내지 않는다(받은 뒤 로컬 판정, 코드에 이유 명시). (b) `make_candidates`는 `tone_ids[:20]`으로 **조용히 자른다** — 사용자가 직접 고른 `source="user"` 목록도 마찬가지. (c) 20개 한도는 후보 파일 하나에 걸리며, 같은 아키타입의 후보 파일이 여러 개 승인되면 합계가 20을 넘는다.

**B-12. 리포트의 상수 PASS (I2)** — 행 4·8·9·11·14·15의 상태는 코드가 측정한 값이 아니라 선언이다. 근거 문자열이 특정 테스트를 가리키므로, 그 테스트가 존재하고 속성이 사라지면 실패하는지가 Phase 2의 검증 대상이다.

**B-13. 경계 처리** — (a) `cli.main`이 `OSError`·`json` 외 예외(예: `BrokenProcessPool`)를 잡지 않아 트레이스백이 나간다. (b) `web.do_POST`의 `int(Content-Length)`는 `_dispatch` 밖이라 비정상 헤더에서 핸들러가 예외로 끝난다. (c) `archetypes_page`의 `href="/recommend?archetype={name}"`은 URL 인코딩이 없어 공백·`&`·`#`이 든 사용자 아키타입 이름에서 링크가 깨진다. (d) `t3k search`의 `--archetype` 기본값이 빈 문자열이라 이름 없는 후보 파일을 만들 수 있다.

**B-14. 거의 상수인 특징열 (matching.py:56)** — `np.ptp(x) > 0`은 정확히 상수인 열만 z=0으로 처리한다. 값이 ULP 수준으로만 다른 열(예: 배음 바닥 −120 dB 근처)은 표준편차가 극소라 z가 비정상적으로 커져 거리를 지배할 수 있다. 데이터 없이 입증할 수 없으므로 기록만 한다(측정 수식을 바꾸면 `ENGINE_VERSION` 재측정이 필요).

### ⚪ INFO

- **I-1.** `t3k approve`는 사용자 확인 절차가 없다. 승인은 후보 파일 해시를 기록하는 행위일 뿐이라, 에이전트가 `approve`와 `download`를 연달아 부를 수 있다. 엔진이 막는 것은 "승인 기록 없이 받기"이고 "사람이 승인했는가"는 SKILL.md 지침에만 있다. 설계 한계로 기록한다.
- **I-2.** `models.Approval`은 사용하는 곳이 없다(`t3k.ApprovalRecord`가 실제 모델). `nam_file.py:102`의 주석("Gate 0 확인 결정도 여기로 들어온다")은 `decide_gate0`이 라벨이 아니라 `listening` 상태에 쓰는 현재 동작과 다르다. 죽은 코드·낡은 주석이다.
- **I-3.** `_hidden_golden`은 아키타입별이 아니라 모든 아키타입의 시행을 합산한 하나의 비율로 70%를 판정한다. 스펙은 방식별 비율을 요구하므로 합치한다.
- **I-4.** 풀이 비는 경우(라이브러리 = 골든뿐) `recommend`는 빈 top5를 오류 없이 돌려준다.

## 3. 기술 분석 요약

- **정확성:** 거리·ΔEQ 정확 top-k 가지치기, Gate 0 임계값 탐색(오탈락 예산 안에서 검출 최대화, 동률 규칙), Q_tech 로그 영역 결합, 결함 주입의 시드 고정은 논리 오류를 찾지 못했다.
- **보안:** 웹은 127.0.0.1 바인드 + Host/Origin 검사, 오디오 경로는 `profile_id`를 사전 조회하므로 경로 주입 없음, 출력 이스케이프 적용. 토큰 파일은 0600/0700. 다운로드 URL은 응답 저장 전에 제거하고, 토큰은 API 호스트에만 보낸다.
- **성능:** B-9 외에는 입력 지문 기반 캐시(`hidden_golden`)와 stat 기반 카탈로그 캐시가 있다.
- **장시간 실행:** `evaluate_batch`·`calibrate_gate0`은 60 s 하트비트를 출력한다. `defects run`은 `evaluate_batch`를 재사용해 같은 하트비트를 갖는다.
