# 1단계 실측 리포트 (2026-11-28)

집계만 싣는다(모델별 점수·목록·ID 없음). 실측 데이터: `local/`(커밋하지 않음).

| # | 인수 조건 | 상태 |
|---|---|---|
| 1 | Q_tech 자동 회귀 ≥ 95% | 통과 |
| 2 | Q_tech 청취 Spearman ≥ 0.6 | 미검증(사용자 필요) |
| 3 | Gate 0 채점(실제 50개 ≥ 98%, 앰프 전용 오탈락 ≤ 5%) | 미검증(사용자 필요) |
| 4 | Gate 0 확인 필요 표시·제외 | 통과 |
| 5 | 추천 자동 검증 ≥ 70%(두 방식) | 미검증(사용자 필요) |
| 6 | 블라인드 청취 7/10 | 미검증(사용자 필요) |
| 7 | 추천 합격 | 미검증(사용자 필요) |
| 8 | 입력 범위 제외(사유) | 통과 |
| 9 | 실패 처리 | 통과 |
| 10 | TONE3000 승인 전 다운로드 0, ≤ 20, ≤ 100/분 | 미검증(사용자 필요) |
| 11 | 골든 없음 안내 | 통과 |
| 12 | 추천 결과 형식 | 통과 |
| 13 | 청취 기준(IR 고정·기록, Gate 0 원출력) | 미검증(사용자 필요) |
| 14 | 아키타입 6개 + 추가·수정 | 통과 |
| 15 | 사용 형태(스킬/CLI·HTML·LLM 호출 없음) | 통과 |
| 16 | 실행 환경(페달 없이 WSL2) | 미검증(사용자 필요) |

## 공통 수치

- 분할(톤 그룹 hash): 조정용 205개·16톤(최대 톤 비중 0.541), 채점용 32개·9톤(최대 톤 비중 0.344)
- Gate 0 판정(라벨/판정): {'amp/needs_review': 13, 'amp/pass': 224, 'amp_cab/needs_review': 16}
- Q_tech 조정: 195개·15톤, 점수 대상 224개, 사분위(0.5 / 1.0 서브모델): {'0.5': [0.3, 5.4, 10.47, 22.6, 76.26], '1.0': [2.14, 32.21, 46.88, 61.24, 75.27]}
- validation_esr 보유: 94/428개(U5: 표시만)

## 행별 증거

### 1. Q_tech 자동 회귀 ≥ 95% — 통과

- 채점용 앰프 전용 Gate 0 pass 29개(9톤) × 변형 9개, 누락 0: 전체 99.6% (에일리어싱 100.0%, 링잉 98.9%, 게이트 100.0%)
- 무력화 검출 테스트: 지표 하나를 상수로 바꾸면 그 결함 회귀율 < 95%(tests/test_measure.py)
- 이 회귀는 '코드가 결함에 반응한다'를 보일 뿐, Q_tech 타당성은 청취 Spearman(행 2)으로만 보인다

### 2. Q_tech 청취 Spearman ≥ 0.6 — 미검증(사용자 필요)

- 표본(5분위 × 3) 생성·Spearman 계산 경로는 테스트로 확인
- 사용자 결과: 없음

### 3. Gate 0 채점(실제 50개 ≥ 98%, 앰프 전용 오탈락 ≤ 5%) — 미검증(사용자 필요)

- 조정(조정용 205개·16톤): θ_slope -17.82 dB/oct, θ_cep 42.56 dB, 조정용 오탈락 2.4%, 합성 양성 검출 실제 IR 9개 몫 95.1% / 코드 합성 응답 몫 100.0%. 임계값 근거는 이 분포뿐(문헌 선례 없음)
- 예비 채점(1회, 소모 기록에서): 채점용 앰프 전용 오탈락 6.2% (32개·9톤, 라벨 기준 잠정(엇갈림은 사용자 청취 확정 전) — 예비 실측), 로컬 amp_cab 검출 0.0% (16개·1톤)
- 예비 수치가 합격선 미달: 오탈락 6.2% > 5%, 검출 0.0% < 98%
- 5.5~14 kHz 기울기 사분위(dB/oct): 로컬 amp_cab [-4.01, -3.04, -2.44, -2.01, 0.43], 조정용 앰프 전용 [-25.22, -7.48, -5.65, -3.18, 3.65] — amp_cab이 더 평탄하면 캐비넷 롤오프가 관측되지 않는 것이라 라벨·캡처 방식을 사용자가 청취로 확인해야 한다(임계값은 이 결과를 보고 바꾸지 않음)
- 실제 풀리그 약 50개 채점은 사용자 수급 후

### 4. Gate 0 확인 필요 표시·제외 — 통과

- 엇갈림·경계 → needs_review 테스트(tests/test_gate0.py, tests/test_pipeline.py)
- 로컬 needs_review: {'amp/needs_review': 13, 'amp_cab/needs_review': 16}; 사용자 결정 0건

### 5. 추천 자동 검증 ≥ 70%(두 방식) — 미검증(사용자 필요)

- 대리 실측(판정 아님): 같은 gear_make+gear_model ≥ 3 그룹 11개 (크기 [3, 3, 5, 5, 5, 7, 8, 11, 26, 28, 111]), 기준선 32.5%(212회), 고차원 18.9%(212회)
- 대리 수치가 합격선(70%) 미달: baseline 32.5%
- 대리 수치가 합격선(70%) 미달: high_dim 18.9%
- 계획은 대리 비율을 낙관적 상한으로 가정했다. 같은 모델 묶음에는 게인·노브 설정이 다른 캡처가 섞여 톤 아키타입 대리로 맞지 않을 수 있다 — 실제 판정은 골든 지정 뒤
- 실제 골든 숨긴 골든 baseline: 판정 불가: 숨긴 골든 시행 0회 < 10회 — 골든 추가 필요
- 실제 골든 숨긴 골든 high_dim: 판정 불가: 숨긴 골든 시행 0회 < 10회 — 골든 추가 필요

### 6. 블라인드 청취 7/10 — 미검증(사용자 필요)

- 시행 생성·채점 테스트(tests/test_listening.py, tests/test_verify_listening.py)
- 사용자 결과: 없음

### 7. 추천 합격 — 미검증(사용자 필요)

- 판정 로직 테스트(tests/test_listening.py)
- 실제 골든 숨긴 골든 baseline: 판정 불가: 숨긴 골든 시행 0회 < 10회 — 골든 추가 필요
- 실제 골든 숨긴 골든 high_dim: 판정 불가: 숨긴 골든 시행 0회 < 10회 — 골든 추가 필요

### 8. 입력 범위 제외(사유) — 통과

- 로컬 428개: 포함 253 {'amp': 237, 'amp_cab': 16}, 제외 175 {'gear_type=pedal': 165, 'gear_type=studio': 10}, 실패 0
- amp_cab 라벨 16개: Gate 0 판정 {'needs_review': 16}. 'cab'은 점수·순위·톤 맵에서 빠지고, 'needs_review'는 사용자 청취 결정 전까지 빠진다

### 9. 실패 처리 — 통과

- 깨진 파일 섞인 배치 테스트(tests/test_runner.py, tests/test_cli.py)
- 로컬 실행 추론 실패 0건(기록·재시도 대상)

### 10. TONE3000 승인 전 다운로드 0, ≤ 20, ≤ 100/분 — 미검증(사용자 필요)

- 목 트랜스포트 테스트(tests/test_t3k.py)
- 실계정 OAuth·검색·다운로드는 사용자

### 11. 골든 없음 안내 — 통과

- GoldenRequired·종료 코드 3 테스트

### 12. 추천 결과 형식 — 통과

- 형식 테스트: tests/test_recommend.py(상위 5·Q_tech·백분위·분해·ΔEQ 기대값 비교)
- 스모크: 대리 아키타입으로 `recommend` 종료 코드 0 — 스모크 — 기준 IR 아님(710732), 합성 DI, 상태 local/smoke-state, 청취 답은 기계 입력

### 13. 청취 기준(IR 고정·기록, Gate 0 원출력) — 미검증(사용자 필요)

- IR 미설정 에러·기록 필드 테스트(tests/test_render.py, tests/test_web.py)
- 기준 IR 확정(#23: 710022/710024/710732 중 69Mars412 GRN)은 사용자

### 14. 아키타입 6개 + 추가·수정 — 통과

- 시드·추가·수정 테스트(test_archetypes.py)

### 15. 사용 형태(스킬/CLI·HTML·LLM 호출 없음) — 통과

- import 허용 목록 일치 테스트(tests/test_imports.py), CLI·서버 테스트
- 스킬 `.claude/skills/nam-map/SKILL.md`: 헤드리스 에이전트가 자연어 요청을 스킬로 받아 `uv run nam-map archetype list`를 실행했다(2026-11-28 실측, 권한 거부 0건)
- MCP 서버는 만들지 않았다(U11, 사용자 확인 대상)

### 16. 실행 환경(페달 없이 WSL2) — 미검증(사용자 필요)

- 포함 253개 측정(현재 엔진 버전 결과), 추론 실패 0; 측정 실행 시간 기록 없음(기록 도입 전 측정)
- 스모크(전 하위 명령, 합성 DI): {'evaluate': 0, 'gate0 calibrate': 0, 'qtech calibrate': 0, 'gate0 score(rehearsal)': 0, 'defects run': 0, 'set-reference-ir': 0, 'set-di': 0, 'features': 0, 'archetype list': 0, 'archetype add': 0, 'archetype golden': 0, 'archetype edit': 0, 'recommend': 0, 'recommend(golden 없음)': 3, 'verify hidden': 0, 'verify proxy': 0, 'verify blind-make': 1, 'verify spearman --sample': 0, 'verify spearman --ranks': 0, 'label': 0, 'gate0 decide': 0, 'archetype ungolden': 0, 'serve /': 0, 'serve /gate0': 0, 'serve /archetypes': 0, 'serve /recommend?archetype=proxy_00': 0, 'serve /qtech': 0, 'serve /audio': 0, 'report': 0}; 기대한 비0 종료 {'recommend(golden 없음)': 3, 'verify blind-make': 1}(골든 없음 3, 자동 검증 미통과 방식의 블라인드 생성 거부 1)
- Python 추론 ↔ NeuralAmpModelerCore 일치, TONE3000 실계정은 사용자
