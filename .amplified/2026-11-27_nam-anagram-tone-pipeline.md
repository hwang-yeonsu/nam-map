# Implementation Plan: NAM A2 프로파일 품질 평가 + 톤 맵·추천 엔진 (Darkglass Anagram 리그용, 1단계)

## 최종 판정
- **판정: 요구사항 확정.** 15라운드에서 5세대 상한(HARD_CAP, 19.0%)으로 멈춘 뒤 사용자 요청으로 재개해, 19라운드에서 모호도 13.0%로 기준(15%)을 통과했다. 목표 0.90 · 제약 0.90 · 성공 기준 0.80.
- **확정된 것:** 1단계 = 품질 평가(Q_tech·Gate 0, 본질) + 톤 맵·추천. Python 엔진 + 에이전트 스킬/MCP + 로컬 HTML, 페달 불필요. A2·앰프 전용·48 kHz만 평가. TONE3000은 자동 검색 + 사용자 승인, 아키타입당 ≤ 20개. 프리셋 생성·페달 적용·연주 검증은 2단계.
- **재개 라운드(R16~R19)에서 정한 것:**
  1. 실물 캐비넷은 시스템 밖이다. Gate 0과 Q_tech는 원출력에서 재고(들리는 대역 가중은 #22), 톤 맵 거리·추천·ΔEQ는 앰프 전용끼리 비교하므로 캐비넷 투영이 필요 없다. 귀로 판단하는 단계는 마샬 4x12 그린백 계열 범용 IR 하나로 고정해 듣는다 (R16)
  2. 블라인드 청취 = 3지선다, 10회 중 7회 (R17)
  3. Gate 0 = 라벨·메타데이터 → 신호 규칙 → 엇갈림은 청취 확인. 검증 전용 실제 풀리그 약 50개로 마지막에 한 번 채점 (R18)
  4. 추천 합격 = 두 방식 중 하나 이상이 자동 70%와 청취 7/10을 모두 통과. 후보 풀은 전체 라이브러리 (R19)
- **미검증 가정 3건 (첫 이정표에서 확인, 틀리면 이 명세를 다시 검토):**
  1. 서드파티 A2 `.nam`을 페달 없이 오프라인 48 kHz로 실행할 수 있다
  2. 개인 TONE3000 계정으로 검색·다운로드 API를 쓸 수 있다 (앰프 전용 후보, Gate 0 검증용 풀리그, 기준 IR 포함)
  3. 인헨서와 실물 파워앰프가 거의 선형인 레벨에서 쓰여, 앰프 블록 뒤 경로를 고정 선형 필터 하나로 볼 수 있다
- **명시적 한계:** 기준 IR로 들은 1단계 청취 합격은 실물 캐비넷에서의 결과를 보증하지 않는다. 그 확인은 2단계 연주 검증 몫이다.

## Metadata
- Interview ID: 182f8e34-1cdf-4cca-9678-945173892ea7
- Mode: requirements-only
- Stage A Rounds: 19 (Generations: 5, 이후 R16~R19는 사용자 요청으로 재개)
- Stage B Rounds: skipped
- Final Requirements Ambiguity: 13.0%
- Final Design Ambiguity: N/A (requirements-only)
- Ontology Stability: 98.7%
- Type: greenfield (워크스페이스에 관련 코드 없음. 입력 문서: `nam_a2_darkglass_anagram.md` v0.2.1 — 이 폴더에는 없음)
- Generated: 2026-11-27T21:12:15+09:00
- Updated: 2026-11-28T03:31:27+09:00 (R16~R19 재개 반영)
- Status: PASSED — R19에서 Gate A(13.0% ≤ 15%)와 Gate B(유사도 98.7% ≥ 85%) 통과, 미해결 회귀 0, 폭 4트랙 충족. 이력: R15에서 5세대 상한(Signal 8)으로 HARD_CAP(19.0%, 미해결 #21·#6·#5) → 사용자 명시 요청으로 재개(라운드 상한 20 적용) → 세 건과 사용자가 새로 제기한 캐비넷·청취 기준 문제를 R16~R19에서 해소. 재개 중 채운 기본값 7건은 사용자 승인(2026-11-28)으로 확정. 8번째 기본값(Gate 0 이진 채점)은 명세 작성 중 추가해 사용자 확인 전
- Questions: 19 planning, 6 deferred-to-design, 1 decide-later
- Regressions: 1 resolved (R16 질문 전 재감사 Goal 0.90 → 0.80, R16 답으로 해소), 0 unresolved
- Breadth (Stage A): Scope ✅, Constraints ✅, Outputs ✅, Verification ✅
- Breadth (Stage B): N/A

## Requirements Clarity (Stage A)
| Dimension          | Score | Anchor  | Weight | Weighted | Justification |
|--------------------|-------|---------|--------|----------|---------------|
| Goal Clarity       | 0.90  | 0.9–1.0 | 0.40   | 0.360    | 수급→평가→톤 맵→골든 지정→추천→검증 흐름과 예외(입력 범위, 승인, 실패, 골든 없음, Gate 0 확인 필요)가 모두 정해져 사용자 스토리를 바로 쓸 수 있음. 톤을 어떤 소리로 듣고 판단하는지(고정 기준 IR)는 R16에서 정함 |
| Constraint Clarity | 0.90  | 0.9–1.0 | 0.30   | 0.270    | 제외 범위, 수치 경계(≤20개/아키타입, 검증용 풀리그 약 50개, 수 시간, 분당 100요청), 데이터·약관(로컬 전용, 재배포 금지), 호환(A2·앰프 전용·48 kHz), 캐비넷·청취 기준(기준 IR 고정), 실행 환경 확정 |
| Success Criteria   | 0.80  | 0.7–0.8 | 0.30   | 0.240    | 1차 0.80 · 감사 0.80. R17~R19로 청취 '통과'(3지선다 7/10), Gate 0 표본·채점(실제 풀리그 약 50개, 라벨 가림, 조정·채점 분리), 추천 합격 규칙(하나 이상 방식, 전체 풀, 시행 ≥ 10)이 정해져 인수 조건마다 기록만으로 테스트를 쓸 수 있음. 남은 것은 설계 파라미터(#6·#7·#22~#24) |
| Context Clarity    | N/A   | —       | —      | —        | greenfield |
| **Total Clarity**  |       |         |        | **0.870** | |
| **Ambiguity**      |       |         |        | **13.0%** | |

## Design Clarity (Stage B)
_생략 — 기본 모드(Stage A만). 아키텍처·데이터 흐름·API 결정은 하류 설계 단계(예: `ralplan`)에서 처음부터 정한다._

## Overview
서드파티 NAM A2 앰프 캡처(.nam)를 원본 리앰핑 데이터 없이 **기술 품질(Q_tech)로 서열화**하고 캐비넷 포함 캡처를 걸러내는 것이 이 프로젝트의 본질이다. 그 위에 사용자가 지정한 아키타입별 골든 캡처를 기준으로 **톤 맵과 추천**을 제공한다. 형태는 Python 엔진 + 에이전트 스킬/MCP + 로컬 HTML 화면이다. 프리셋 생성과 Anagram 적용은 2단계다.

배경: 사용자의 주 신호 경로는 `기타 → Darkglass Anagram(앰프 전용 NAM A2 + FX) → 진공관 인헨서 → 리얼 앰프 FX Return → 리얼 캐비넷`이다. 체인 끝 캐비넷 IR을 켠 인이어 경로도 있지만 계획 단계이고 확인되지 않았다. 뒤에 실물 캐비넷이 있으므로 캐비넷 성분이 들어간 프로파일은 쓸 수 없고, 공개 프로파일은 품질 편차가 크다.

캐비넷 원칙(R16): 실물 캐비넷(과 인헨서·파워앰프)은 시스템 밖에 있다. 골든 캡처와 후보가 모두 앰프 전용이라, 앰프 전용끼리 비교하면 공통 캐비넷 몫은 차이에서 지워진다. 그래서 톤 비교에서는 캐비넷을 투영하지 않고, Gate 0과 Q_tech는 원출력에서 잰다. 앰프 전용 원음은 귀로 판단할 수 없으므로, 귀로 판단하는 단계만 고정 기준 IR 하나로 렌더해 듣는다.

## Goal
사용자(본인 리그 전용)가 에이전트에게 자연어로 요청하면, 로컬 폴더와 TONE3000(사용자 승인 목록)에서 모은 A2·앰프 전용·48 kHz NAM 프로파일을 캐비넷 포함 여부로 거르고 Q_tech로 서열화하며, 사용자가 지정한 아키타입별 골든 캡처를 기준으로 두 매칭 방식의 상위 후보를 나란히 추천하고, 그 결과를 자동 검증과 블라인드 청취로 확인할 수 있게 한다. 귀로 판단하는 단계는 모두 고정 기준 IR(마샬 4x12 그린백 계열)로 듣는다.

## Constraints
**사용 형태**
- 개인용(본인 리그). 공개 배포는 목표가 아님.
- Python 코어 엔진 + 에이전트 스킬/MCP. 자연어 해석은 에이전트가 맡고 **엔진은 LLM API를 호출하지 않는다.**
- 청취·진단은 로컬 HTML 화면.
- 이 Linux(WSL2)에서 실행. **1단계는 페달·USB 연결 없이 끝까지 동작**해야 한다.

**입력 범위**
- 점수·순위 대상은 **A2 + 앰프 전용 + 48 kHz**만. A1, 페달 캡처, 캐비넷 포함(풀리그), 48 kHz 외는 리포트에 "제외(사유)"로만 표시.
- 출처: 로컬 폴더 + TONE3000 API.

**TONE3000 수급 (약관 준수)**
- 아키타입별 자동 검색(앰프 전용, A2, 다운로드순) → 후보 목록 → **사용자가 목록을 승인한 뒤에만 다운로드.**
- 아키타입당 후보 ≤ 20개.
- 약관: 사용자 요청 시에만 다운로드, 카탈로그 대량 다운로드·스크래핑·미러링 금지, 요청 한도(기본 분당 100) 준수, 재배포 금지, 제작자 라이선스 보존. 사용자 TONE3000 계정(OAuth)으로 접근.
- 받은 모델과 측정 결과는 로컬에만 둔다.
- Gate 0 검증 전용 풀리그(amp-cab) 약 50개(R18): 사용자가 목록을 승인한 뒤에만 다운로드한다. 점수·순위·톤 맵에 넣지 않고 로컬에만 둔다. 이 다운로드가 약관의 "사용자 요청"에 해당하는지는 위험(약관 해석)과 미검증 가정 2에 포함한다.

**평가·실패 처리**
- 전체 평가(초기 6개 아키타입 기준 약 6×20개 + 로컬 폴더. 아키타입을 추가하면 늘어남)는 수 시간까지 허용.
- 배치는 실패로 멈추지 않는다. 읽을 수 없거나 지원하지 않는 파일은 "실패(사유)"로 기록한다.
- TONE3000 요청 제한·오류는 대기 후 재시도하고, 계속 실패하면 그 항목만 실패 처리한다.
- 골든 캡처가 없는 아키타입에 대한 추천 요청은 **추천하지 않고 "골든 캡처 지정 필요"를 안내**한다(조용한 대체 금지).
- Gate 0은 라벨·메타데이터(TONE3000 gear, .nam metadata gear_type) → 신호 규칙(원출력) 순으로 판정한다(R18). 둘이 엇갈리거나 측정값이 임계값 근처인 항목은 조용히 탈락시키지 않고, 리포트에 측정값과 함께 "확인 필요"로 표시한다. 사용자가 기준 IR로 듣고 결정하기 전까지 이 항목은 점수·순위·톤 맵에서 빠진다.

**캐비넷·청취 기준 (R16)**
- 실물 캐비넷과 인헨서·파워앰프는 시스템 밖이다. Gate 0과 Q_tech는 앰프 전용 원출력에서 잰다. 톤 맵 거리·추천·ΔEQ는 앰프 전용 출력끼리 비교하므로 캐비넷을 투영하지 않는다. 들리는 대역 가중(거리·Q_tech)과 라우드니스 정규화에 기준 IR 응답을 쓸지는 설계에서 정한다(#22).
- 귀로 판단하는 모든 단계(골든 지정, Q_tech 청취 순위, 블라인드 청취, Gate 0 확인 필요 항목)는 고정 기준 IR 하나로 렌더한다. 기준 IR = 마샬 4x12 그린백 계열의 범용 IR 하나. 기존 프리셋 체인 끝의 캐비넷 시뮬(꺼져 있음)을 참고해 고른다. 1순위 후보는 #23.
- 기준 IR은 페달 없이 쓸 수 있는 로컬 파일이어야 한다. IR 파일도 재배포하지 않는다.
- 모든 청취 결과(골든 지정 포함)에 사용한 IR을 기록한다.
- 한계: 기준 IR로 들은 청취 합격은 실물 캐비넷에서의 결과를 보증하지 않는다. 그 확인은 2단계 연주 검증 몫이다.

**레퍼런스·매칭**
- 아키타입의 정답 = 사용자가 순위·톤 맵 위에서 직접 고른 골든 캡처. 음반 스템은 쓰지 않는다.
- 아키타입은 설계서의 6개로 시작하고, 사용자가 골든 캡처를 지정해 추가·수정할 수 있다.
- 매칭은 **고차원 방식과 단순 기준선 방식 둘 다** 제공하고 결과를 나란히 보여 사용자가 고른다. "96차원 이상 고정"은 요구사항이 아니다.
- 추천 결과: 요청마다 방식별 상위 5개, 각 후보에 Q_tech·거리 분해·ΔEQ 제안값.
- 두 방식 각각의 검증 결과를 함께 보여 준다. 추천 합격 검증을 통과하지 못한 방식도 결과에 남기되 "검증 미통과"로 표시한다(R19).

**구현 방침**
- 외부 레포 `basster6/anagram-tone-maker`는 참고만 하고 의존하지 않는다(독립 구현). 2단계의 프리셋 직렬화·USB 전송도 자체 구현 대상이다.

## Non-Goals
1단계에서 하지 않는 것:
- 프리셋 생성, Anagram으로 USB 전송·적용 (2단계)
- 실제 연주 검증 (2단계, 페달 적용 이후)
- 리그 보정(픽업·인헨서·캐비넷 변경 보정), 블록 카탈로그 동기화, 마켓플레이스 인덱싱 (2단계 이후)
- 음반 스템 기반 보정(설계서 §4.1 2차 투영)
- TONE3000 전체 자동 수집
- TypeScript/WebHID 앱, 엔진의 자체 LLM 호출 (설계서 본문 대신 메모의 형태 채택)
- A1·페달·풀리그·48 kHz 외 프로파일의 점수화
- 공개 배포, 받은 모델·측정 결과의 재배포
- SPICE 회로 시뮬레이션 (기본 제외, Deferred Decisions 참고)
- 앰프 블록 뒤 경로(인헨서·파워앰프·실물 캐비넷)의 시뮬레이션. 청취는 고정 기준 IR로 대신한다 (R16)
- 청취 IR을 여러 개 두고 바꿔 듣기. 기준 IR은 하나로 고정한다 (R16. Gate 0 임계값 조정용 합성 양성에 쓰는 다양한 IR은 청취용이 아님)

## Acceptance Criteria
- [ ] **Q_tech 자동 회귀:** 정상 프로파일 출력에 결함(에일리어싱, 고역 링잉, 게이트 끊김)을 넣은 변형이 원본보다 낮은 Q_tech를 받는 비율 ≥ 95%.
- [ ] **Q_tech 최종 합격:** 사용자가 프로파일 10~20개를 기준 IR로 렌더해(음량 맞춤) 듣고 매긴 순위와 Q_tech 순위의 순위상관(Spearman) ≥ 0.6. (표본 선정은 #24)
- [ ] **Gate 0 채점:** 라벨을 가린 채 신호 규칙만으로 채점한다. 채점은 '확인 필요' 범위 없이 임계값 하나로 가른 이진 판정으로 한다(범위를 넓혀 합격선을 피할 수 없게 — 명세 작성 중 추가한 기본값, 사용자 확인 전). 검증 전용 실제 풀리그(amp-cab) 약 50개에서 캐비넷 포함 검출률 ≥ 98%(50개 기준 놓침 ≤ 1), 채점용 앰프 전용(≥ 20개)에서 오탈락률 ≤ 5%. 앰프 전용 수급분은 조정용과 채점용으로 나눈다. 임계값은 합성 양성(조정용 앰프 전용 출력 × 다양한 캐비넷 IR)과 조정용 앰프 전용 분포로만 맞추고, 채점용 세트(실제 풀리그, 채점용 앰프 전용)는 조정에 쓰지 않으며 마지막에 한 번 채점한다. 정답 라벨은 Gate 0과 라벨이 엇갈린 항목만 사용자가 기준 IR로 들어서 확정한다. (R18, #21 해결)
- [ ] **Gate 0 확인 필요:** 라벨·메타데이터와 신호 규칙이 엇갈리거나 측정값이 임계값 근처인 항목은 리포트에 "확인 필요(측정값)"로 나오고, 사용자가 기준 IR로 듣고 결정하기 전까지 점수·순위·톤 맵에서 빠진다.
- [ ] **추천 자동 검증:** 골든 ≥ 2개인 아키타입에서 골든 하나를 숨기고 나머지 골든으로 기준을 만들었을 때, 숨긴 골든이 후보 풀(평가된 전체 라이브러리에서 기준으로 쓴 골든을 뺀 것) 상위 5위 안에 드는 비율 ≥ 70%. 두 매칭 방식 각각 측정해 함께 보고한다. 골든 1개인 아키타입은 빠진다. 숨긴 골든 시행이 10회 미만이면 합격 여부 대신 "판정 불가 + 골든 추가 안내"를 낸다. (R19. 상위 5위의 우연 확률은 약 120개 풀에서 약 4%)
- [ ] **블라인드 청취:** 자동 검증을 통과한 방식마다 10회 시행해 7회 이상 통과. 1회 = 골든 X를 듣고 보기 3개(그 방식의 추천 1위 + 대조 2개) 중 X에 가장 가까운 것을 고른다. 추천을 고르면 통과. 대조는 같은 후보 풀의 상위 5위 밖에서 무작위로 고른다. 모든 보기는 기준 IR로 렌더하고, 같은 DI 클립·음량 맞춤·이름과 순서 숨김을 적용하며, 골든 자신은 보기에서 뺀다. (R17. 찍어서 7/10 이상일 확률 ≈ 2.0%)
- [ ] **추천 합격:** 자동 검증(≥ 70%)과 블라인드 청취(≥ 7/10)를 모두 통과한 방식이 하나 이상이다. 통과하지 못한 방식도 결과에 남기되 "검증 미통과"로 표시한다. (R19, #5 해결)
- [ ] **입력 범위:** A1·페달·amp-cab·48 kHz 외 파일은 점수 없이 "제외(사유)"로 리포트에 나온다.
- [ ] **실패 처리:** 읽을 수 없는 .nam이 섞인 배치가 중단 없이 끝나고, 그 파일은 "실패(사유)"로 표시된다.
- [ ] **TONE3000:** 사용자 승인 전에는 어떤 모델도 다운로드되지 않는다. 아키타입당 후보 ≤ 20개. 요청률 ≤ 분당 100.
- [ ] **골든 없음:** 골든 캡처가 없는 아키타입의 추천 요청은 추천 없이 "골든 캡처 지정 필요" 안내를 돌려준다.
- [ ] **추천 결과:** 요청마다 방식별 상위 5개가 나오고, 각 후보에 Q_tech·거리 분해·ΔEQ 제안값이 있다.
- [ ] **청취 기준:** 골든 지정·Q_tech 청취 순위·블라인드 청취·Gate 0 확인의 모든 재생이 고정 기준 IR 하나로 렌더되고, 결과마다 사용한 IR이 기록된다. Gate 0 판정은 원출력에서 한다.
- [ ] **아키타입:** 설계서 6개가 처음부터 있고, 사용자가 골든 캡처 지정으로 아키타입을 추가·수정할 수 있다.
- [ ] **사용 형태:** 평가, 톤 맵 구축, 골든 지정, 추천, 검증을 에이전트(스킬/MCP)로 요청할 수 있고, 청취·진단은 로컬 HTML에서 한다. 엔진 코드에 LLM API 호출이 없다.
- [ ] **실행 환경:** 1단계 전 기능이 페달 연결 없이 이 Linux(WSL2)에서 동작한다.

## Decisions Made
### Architecture
_deferred to downstream design pass_
### Data Flow
_deferred to downstream design pass_
### API Design
_deferred to downstream design pass_
### UI/UX
_deferred to downstream design pass_
### Error Handling
_deferred to downstream design pass_ (요구사항 수준의 실패 동작은 Constraints에 있음)

## Tradeoffs Accepted
_deferred to downstream design pass_

## Alternatives Considered
_deferred to downstream design pass_

## Risks & Mitigations
_표는 하류 설계 단계에서 작성._ Stage A에서 드러난 위험(설계 단계 입력):
- **가장 큰 실현 가능성 가정:** `neural-amp-modeler` v0.13.0(2026-06-02)에 slimmable WaveNet(A2) 코드가 있으나, 서드파티 A2 .nam을 오프라인에서 48 kHz로 로드·실행할 수 있는지는 미검증. 불가하면 "페달 없이 1단계 완결" 제약과 충돌한다.
- **두 번째 미검증 가정 — TONE3000 접근:** API 세부는 문서 요약(서브에이전트)에 근거한다. 문서는 검색이 강하게 제한된다며 Select(OAuth) 흐름을 권장한다. 개인 계정으로 client credential을 받아 검색 API를 쓸 수 있는지는 확인 안 됨. 안 되면 R9의 "자동 검색 + 목록 승인"을 "Select 흐름에서 사용자가 직접 고르기"로 바꿔야 할 수 있다.
- **Gate 0 검증 불가 충돌 (해결, R18):** R13 합격선에 필요한 캐비넷 포함 표본을 검증 전용 실제 풀리그 약 50개(사용자 승인 다운로드)로 확보해 채점한다(#21).
- **약관 해석:** 사용자 요청으로 받은 모델을 로컬 라이브러리에 두고 반복 평가하는 것이 약관의 "캐싱 금지"에 걸리지 않는지 확인 필요. R18의 검증 전용 풀리그와 #23의 IR 다운로드도 같은 확인 대상이다.
- **라벨 잡음:** TONE3000 gear 라벨도 오기재가 있을 수 있어 Gate 0 98% 측정은 검수된 표본이 필요. R18: Gate 0과 라벨이 엇갈린 항목만 사용자가 기준 IR로 들어서 정답을 확정한다.
- **골든 표본 수:** 아키타입당 골든이 적으면 고차원 거리 추정이 불안정할 수 있음(R4에서 두 방식 병행으로 대응).
- **2단계 장벽:** 페달로 .nam을 올리는 공개 프로토콜이 없음(anagram-tone-maker 액션 목록에도 없음). 현재는 Darkglass Suite 수동 업로드뿐.
- **뒤쪽 경로 선형 가정 (R16):** 인헨서나 실물 파워앰프를 세게 밀면 앰프 블록 뒤 경로를 고정 선형 필터로 볼 수 없어, 기준 IR 청취와 실물 소리가 더 벌어진다. "1단계 청취 합격은 실물 결과를 보증하지 않는다"는 한계로 둔다.
- **기준 IR ≠ 방 안의 캐비넷 소리 (R16):** 클로즈 마이크 IR은 방에서 듣는 실물 캐비넷과 고역·저역이 다르다. 골든은 기준 IR로 듣고 고르므로 레퍼런스 맵이 이 IR을 물려받는다.
- **dB 특징 조건 (R16):** 공통 캐비넷이 거리에서 지워지는 것은 특징이 dB(로그 크기)일 때만 성립한다. 선형 크기·광대역 집계 특징은 캐비넷에 따라 값이 달라진다(#15, #22). 설계서 원문이 이 폴더에 없어 특징 정의를 직접 확인하지 못했다.
- **합성 조정의 한계 (R18):** 합성 양성으로 맞춘 임계값이 실제 풀리그에 안 맞을 수 있다. 실제 세트 채점에서 드러나지만, 그 세트로 다시 조정하면 채점용으로 쓸 수 없게 된다.
- **기준 IR 확보 (R16):** 1순위 후보 IR을 페달 없이 받을 수 있는지, 기존 프리셋 IR(710732)이 팩의 어느 IR인지 확인되지 않았다(#23). 710732가 마샬이 아니면 인이어 경로 소리와 기준 IR이 다르다.
- **대조 난이도 (R19):** 대조를 전체 풀에서 무작위로 뽑으면 대개 다른 게인 계열이라 쉽게 구분되어, 블라인드 청취가 쉽게 통과될 수 있다(#6).

## Verification Plan
_deferred to downstream design pass_ (합격선은 Acceptance Criteria에 있음)

## Open Design Questions
| # | Question | Origin | Placeholder |
|---|----------|--------|-------------|
| 1 | 메타데이터 없는 로컬 .nam이 페달 캡처인지 앰프인지 어떻게 가릴지(.nam 내부 metadata의 gear_type 등 활용 여부). Gate 0은 캐비넷만 검출함 | Stage A R11 | _to be resolved by downstream planning pass_ |
| 2 | TONE3000 gear 라벨 오기재를 걸러 Gate 0 검증 표본을 만드는 방식 — R18: Gate 0과 라벨이 엇갈린 항목만 사용자가 기준 IR로 들어서 확정. 확인 화면과 절차는 설계 | Stage A R13·R18 | _to be resolved by downstream planning pass_ |
| 3 | 단순 기준선 매칭 방식의 정의(예: 두 입력 레벨 EQ 곡선 + 배음 비율) | Stage A R4 | _to be resolved by downstream planning pass_ |
| 4 | 골든 캡처 1~N개로 아키타입 기준점·공분산을 만드는 방식 | Stage A R2 | _to be resolved by downstream planning pass_ |
| 5 | 숨긴 골든 찾기 합격 규칙 — **해결(R19):** 두 방식 중 하나 이상 통과, 후보 풀 = 평가된 전체 라이브러리 − 기준 골든, 골든 1개 아키타입 제외, 숨긴 골든 시행 ≥ 10(미만이면 판정 불가). 남은 설계: N−1개 골든으로 기준 만들기(#4) | Stage A R3·R13·R19 | 인수 조건 '추천 자동 검증'·'추천 합격' |
| 6 | 블라인드 청취 — **판정 해결(R17):** 3지선다 10회 중 7회, 기준 IR·같은 DI·음량 맞춤·이름과 순서 숨김·골든 제외. 남은 설계: DI 클립 선정(직접 연주한 DI 녹음 여부, 길이), 아키타입별 시행 배분, 대조 추출 시드, 대조 난이도(전체 풀 무작위면 대개 다른 게인 계열이라 쉬움) | Stage A R3·R13·R17·R19 | _to be resolved by downstream planning pass_ |
| 7 | 결함 주입 방법(종류·강도, 신호 수준 주입). 들리는 대역 가중(#22)과 함께 정한다 — 가중이 0인 대역에 넣은 결함은 '원본보다 낮음'을 만들 수 없다 | Stage A R7·R16 | _to be resolved by downstream planning pass_ |
| 8 | 자연어 요청 → 아키타입·부분공간 가중 해석 규칙(에이전트 동작), 모호할 때 되묻기 | Stage A R10 | _to be resolved by downstream planning pass_ |
| 9 | TONE3000 접근 확인: 개인 계정으로 client credential 발급·검색 API 사용 가능 여부, OAuth 흐름(PKCE / device flow / Select), 토큰 보관 | Stage A R9 | _to be resolved by downstream planning pass_ |
| 10 | 2단계: 프리셋 직렬화·USB 전송 자체 구현 범위, .nam 업로드 불가 문제 | Stage A R1·R12 | _to be resolved by downstream planning pass_ |
| 11 | Q_tech 세부(ASR·R_ring·D_dyn·E_meta 정의, 시그모이드 s_k·τ_k, 가중치 [0.35, 0.25, 0.25, 0.15], 가중 기하평균) — 설계서 제안, 미승인 | 설계서 §3.4 | _to be resolved by downstream planning pass_ |
| 12 | E_meta 아키텍처 가중치(A2-Full 1.0 / A2-Lite 0.92 / A1 0.80) — A2 Full/Lite는 같은 파일의 실행 크기(slimmable)이고 A1은 평가 제외라 재정의 필요 | 설계서 §3.4 + 사전 확인 | _to be resolved by downstream planning pass_ |
| 13 | Gate 0 신호 규칙(5.5~14 kHz 기울기 < −18 dB/oct, 켑스트럼 0.4~4.0 ms 피크 > θ_cep)의 임계값과 '임계값 근처' 범위 — 설계서 제안. 라벨과의 결합 방식은 R18에서 확정(라벨·메타데이터 → 신호 규칙 → 엇갈림·경계는 청취 확인), 임계값은 합성 양성·조정용 앰프 전용으로 맞춤 | 설계서 §3.3 + R18 | _to be resolved by downstream planning pass_ |
| 14 | 측정 규격(S1~S3 자극, −18 LUFS 정규화, 64-sample 블록) — 설계서 제안, 미승인. 정규화를 원출력 전 대역에서 하면 캐비넷이 깎을 고역 피즈가 레벨 맞춤을 비튼다(#22) | 설계서 §3.2 + R16 | _to be resolved by downstream planning pass_ |
| 15 | 고차원 특징 공간(64D 비선형 + 32D ERB 선형)과 거리(수축 블록 마할라노비스, α=0.65/0.25/0.10, γ, λ=0.35) — 설계서 제안, 미승인. 캐비넷 투영 없이 비교하려면 특징이 dB(로그 크기)여야 한다(R16). 선형 크기·광대역 집계 특징은 별도 처리(#22) | 설계서 §4.2~4.4 + R16 | _to be resolved by downstream planning pass_ |
| 16 | ΔEQ 게인 제약: 설계서 ±4.5 dB는 장비 한계가 아님(Anagram Parametric EQ `fil4`는 ±18 dB). 품질 제약으로 둘지 | 설계서 §4.4 + 사전 확인 | _to be resolved by downstream planning pass_ |
| 17 | 1단계에 넣을 진단 뷰(거리 분해, 평행좌표, 거리 행렬 히트맵·덴드로그램, 선택적 UMAP/PCA + Trustworthiness) — 설계서 제안, 미승인 | 설계서 §4.5 | _to be resolved by downstream planning pass_ |
| 18 | 저장소(DuckDB/Parquet 등)와 증분 재평가(새 파일만) — 설계서 제안, 미승인 | 설계서 §7 | _to be resolved by downstream planning pass_ |
| 19 | 평가 시 A2 실행 크기(Full/Lite) 중 무엇을 측정할지(둘 다?) | 사전 확인 | _to be resolved by downstream planning pass_ |
| 20 | 오프라인 A2 추론 경로 검증과, 불가할 때의 대안 | 사전 확인 | _to be resolved by downstream planning pass_ |
| 21 | Gate 0 양성 표본 — **해결(R18):** 검증 전용 실제 풀리그 약 50개(승인 다운로드)로 라벨을 가린 채 1회 채점, 임계값은 합성 양성으로 조정. 남은 설계: 검증 세트의 앰프·캐비넷·마이크 다양성과 검색 조건, 앰프 전용을 조정용·채점용으로 나누는 비율 | 명세 검토: R9·R11과 R13 충돌 → R18 | 인수 조건 'Gate 0 채점' |
| 22 | 들리는 대역 가중과 정규화: 거리·Q_tech에서 약 5.5 kHz 위 차이와 결함을 얼마나 덜 셀지(기준 IR 응답이나 캐비넷 통과 대역에서 유도), 라우드니스 정규화 대역, 광대역 집계 특징의 처리. 가중은 0이 아니어야 결함 주입 기준(#7)과 양립한다 | Stage A R16 | _to be resolved by downstream planning pass_ |
| 23 | IR 수급: 기준 IR 1순위 후보 = TONE3000 톤 82871 "TJ3 Gen 3 IR Pack (Marshall, Orange, VOX)"(Tone Junkie)의 `TJ3 69Mars412 GRN 121-545`(1969 마샬 4x12, 그린백 T1221, SM545 + Royer 121, 라이선스 T3K). 페달 없이 로컬 파일로 받는 경로(TONE3000 승인 다운로드 / Suite 캐시), 기존 프리셋 IR 710732가 팩의 어느 IR인지 확인, 샘플레이트를 48 kHz로 맞추기. Gate 0 합성 양성용 다양한 캐비넷 IR 세트의 구성과 출처 | Stage A R16·R18 | _to be resolved by downstream planning pass_ |
| 24 | Q_tech 청취 순위(Spearman) 표본 10~20개 선정: Q_tech 범위 전체에서 고르게 뽑기(범위가 좁으면 상관이 낮게 나옴) | Stage A R19 검토 | _to be resolved by downstream planning pass_ |
| 25 | 평상시 추천 목록에서 골든 자신을 표시할지 뺄지(블라인드 청취 보기에서는 뺌) | Stage A R17 검토 | _to be resolved by downstream planning pass_ |

## Deferred Decisions
| Item | Context | Placeholder |
|------|---------|-------------|
| SPICE 회로 시뮬레이션 응답을 레퍼런스에 포함할지 | R2: "구현 가치가 있다고 판단되면 포함". 가치 판단 기준은 미정 | 1단계 제외. 골든 캡처만으로 부족하다고 확인되면 재검토 |
| 2단계(프리셋 생성·페달 적용·연주 검증·리그 보정·블록 동기화) 세부 요구사항 | R6·R12에서 1단계 밖으로 미룸 | 1단계 완료 후 별도 pre-amp |
| NAM 로더 2개 병렬 블렌드 | 기존 프리셋은 TONE3000 블록 2개를 병렬로 섞는다. 1단계는 단일 프로파일만 평가·추천 | 2단계 프리셋 설계에서 검토 |
| 페달 캡처(예: TS808 모델) + 앰프 조합 평가 | R11에서 페달 캡처는 점수 대상에서 제외. 기존 프리셋은 TONE3000 블록에 페달 모델도 씀 | 2단계 이후 검토 |

## Assumptions Exposed & Resolved
| Assumption | Challenge | Resolution |
|------------|-----------|------------|
| 프리셋 배포·블록 동기화는 새로 만들어야 함 | `anagram-tone-maker`(MIT)가 Python USB 제어·검증·MCP·측정·블록 갱신을 이미 제공 | 그래도 독립 구현, 참고만 (R1) |
| 정답 = 골든 캡처 + 음반 스템 + SPICE | 데이터 확보 가능성·비용 | 골든은 사용자가 순위 위에서 지정, 스템 제외, SPICE 조건부 (R2) |
| ABX면 추천 검증 충분 | 합격선 없음 | 자동 + 청취 검증, 합격선은 R13 (R3, R13) |
| 모든 계산을 96차원 이상에서 해야 함 | 골든이 몇 개뿐이면 고차원 거리가 오히려 불안정 | 고차원·단순 두 방식 병행, 사용자 선택 (R4) |
| 4개 계층이 동등하게 중요 | 본질이 무엇인가 | 품질 평가(Q_tech·Gate 0)가 본질 (R5) |
| 설계서 로드맵 전체가 첫 목표 | 가장 작은 가치 단위 | 1단계 = 품질 평가 + 톤 맵·추천 (R6) |
| Q_tech가 맞는지 증명할 정답이 없음 | 검증 수단 | 결함 주입(자동) + 청취 순위(최종) (R7) |
| TONE3000은 추후 과제 | 최초 톤 맵에 데이터 필요 | 1단계에 API 수급 포함 (R8) |
| 대표 프로파일을 자동으로 대량 다운로드 | 약관: 대량 다운로드 금지, 사용자 요청 시만 | 자동 검색 + 사용자 승인, ≤20개/아키타입 (R9) |
| 본문(TS 앱 + 자체 LLM) vs 메모(Python + 스킬/MCP) | 서로 충돌 | 스킬/MCP + 로컬 HTML, 자체 LLM 없음 (R10) |
| 어떤 .nam이든 평가 | 입력 혼재 | A2·앰프 전용·48 kHz만 (R11) |
| 연주 검증은 1단계 포함 | R6(페달 적용 제외)와 충돌, .nam 업로드 불가 | 2단계로 미룸 (R12) |
| A2-Full/A2-Lite는 별도 프로파일 | slimmable 구조 확인(Anagram `SlimSize` 파라미터) | 같은 파일의 실행 크기 → 설계에서 재정의 (사전 확인) |
| ΔEQ ±4.5 dB는 장비 한계 | Anagram Parametric EQ(`fil4`) 게인 ±18 dB | 설계 선택으로 재분류 (사전 확인) |
| 프리셋당 씬 126개 | 확인 | 사실(KosmOS 1.16에서 3→126) (사전 확인) |
| "Full 5개 / Lite 9개 동시 적재", "1.19.1 입력 레벨 수정" | 출처 미확인 | 미확인 상태로 2단계 설계에 넘김 (사전 확인) |
| 실물 캐비넷이 시스템 밖이면 톤 평가 전체에 고정 캐비넷 시뮬이 필요하다 | 골든·후보가 모두 앰프 전용이라 dB 특징에서 공통 캐비넷은 차이에서 지워짐. 앰프 전용 원음은 귀로 판단할 수 없음 | Gate 0·Q_tech는 원출력, 톤 맵 거리·추천은 앰프 전용끼리 비교(캐비넷 투영 없음). 귀로 판단하는 단계만 마샬 4x12 그린백 계열 IR 하나로 고정 (R16) |
| 블라인드 청취 10회 중 7회면 충분한 증거다 | 2지선다면 찍어서 통과할 확률 17.2% | 3지선다로 바꿔 같은 7/10의 우연 통과 ≈ 2.0% (R17) |
| Gate 0은 amp-cab 50개와 특성을 비교해 판정한다 (사용자 질문) | 판정은 신호 규칙이고 50개는 채점용 시험지. 같은 표본으로 조정·채점하면 점수가 부풂 | 층층이 판정, 실제 50개는 마지막 1회 채점, 임계값은 합성으로 조정 (R18) |
| Gate 0 검증 표본은 승인된 수급에서 나온다 | 앰프 전용 검색으로는 양성이 0개 | 검증 전용 풀리그 약 50개를 사용자 승인으로 다운로드 (R18) |
| 상위 5위 안 70%는 후보 풀과 무관한 기준이다 | 우연 확률이 풀 크기에 따라 약 4%(전체)~25%(아키타입 20개) | 후보 풀 = 전체 라이브러리 − 기준 골든, 하나 이상 방식 통과, 시행 ≥ 10 (R19) |

## Ontology (Key Entities)
| Entity | Type | Fields | Relationships |
|--------|------|--------|---------------|
| NAMProfile | core domain | 파일, architecture(A2), size(Full/Lite), sample_rate, gear, 출처(로컬/TONE3000), license, content_hash | CabLeakGate가 거름, QtechScore가 점수화 |
| QtechScore | core domain | 0~100 점수, 하위 지표 | NAMProfile의 점수, DefectInjection·청취 순위로 검증 |
| CabLeakGate | process | 통과/탈락/확인 필요, 사유, 측정값. 라벨·메타데이터 → 신호 규칙(원출력) → 엇갈림·경계는 청취 확인 | NAMProfile을 거름, SyntheticCabSet으로 임계값 조정, LabelSet으로 채점 |
| TestStimulus | supporting | 측정용 자극 세트 | CabLeakGate·QtechScore·ToneFeatureVector의 입력 |
| ToneFeatureVector | value object | 고차원 특징(비선형 + 선형) | NAMProfile에서 추출, MatchScore에 사용 |
| BaselineMatcher | process | 단순 특징 기반 매칭 | 고차원 매칭의 대안, 결과를 나란히 비교 |
| ToneMap | supporting | 전체 프로파일의 특징 배치 + Q_tech 순위 | ReferenceAnchor 선택의 바탕 |
| Archetype | supporting | 이름, 골든 캡처 목록. 6개로 시작, 사용자 추가·수정 | ReferenceAnchor로 정의됨 |
| ReferenceAnchor | supporting | 아키타입별 골든 캡처(사용자가 ReferenceIR로 듣고 지정) | ToneMap에서 선택, MatchScore의 기준 |
| MatchScore | value object | 방식별 상위 5, Q_tech, 거리 분해, ΔEQ 제안값, 방식별 검증 결과('검증 미통과' 표시). 골든 없으면 추천 불가 | Archetype 기준 추천 결과 |
| DeltaEQ | value object | EQ 제안값 | MatchScore의 일부 |
| ToneRequest | supporting | 자연어 요청(에이전트가 해석) | AgentToolSurface로 들어와 추천을 촉발 |
| RankingReport | value object | 순위, 제외(사유), 실패(사유), 확인 필요(측정값) | 평가 배치의 산출물 |
| RepresentativeSet | supporting | 아키타입별 TONE3000 후보(≤20) | DownloadApproval 뒤 다운로드 |
| DownloadApproval | event | 사용자 목록 승인(아키타입 후보, Gate 0 검증용 풀리그) | TONE3000 다운로드를 허용 |
| LabelSet | supporting | Gate 0 채점용 정답: 검증 전용 실제 풀리그 약 50개 + 채점용 앰프 전용. 라벨은 엇갈린 것만 청취로 확정 | CabLeakGate 채점(조정에는 쓰지 않음) |
| SyntheticCabSet | supporting | 조정용 앰프 전용 출력 × 다양한 캐비넷 IR로 만든 합성 양성 | CabLeakGate 임계값 조정 전용(채점에는 쓰지 않음) |
| DefectInjection | process | 인위 결함 변형 | QtechScore 자동 회귀 검증 |
| VerificationRun | process | 결함 주입, Gate 0 채점, 숨긴 골든 찾기(전체 풀, 시행 ≥ 10), 블라인드 청취(3지선다 7/10) + 합격선. 추천 합격 = 하나 이상 방식 통과 | QtechScore·CabLeakGate·MatchScore 검증 |
| DiagnosticView | supporting | 로컬 HTML: 청취(ReferenceIR로 렌더), 거리 분해, 두 방식 비교, Gate 0 확인 필요 항목 | RankingReport·MatchScore를 보여줌 |
| AgentToolSurface | supporting | 스킬/MCP 도구 | 사용자 요청의 입구 |
| TONE3000 | external system | 검색·다운로드 API, OAuth, 분당 100요청, 약관 | RepresentativeSet의 출처 |
| RigProfile | supporting | 주 경로(Anagram→인헨서→앰프 Return→실물 캐비넷), 보조 경로(인이어, 체인 끝 캐비넷 IR — 계획·미확인) | 앰프 전용 제약과 ReferenceIR의 근거 |
| ReferenceIR | supporting | 청취 기준 캐비넷 IR 하나(마샬 4x12 그린백 계열 범용 IR, 1순위 후보 #23), 로컬 파일, 결과마다 기록 | 귀로 판단하는 모든 단계의 렌더에 사용. Gate 0 판정에는 쓰지 않음 |
| AnagramPreset | supporting (2단계) | 프리셋 JSON | PresetDeployer가 전송 |
| PresetDeployer | process (2단계) | 자체 구현 USB 전송 | AnagramDevice로 전송 |
| RigCompensation | process (2단계) | 픽업·인헨서·캐비넷 보정 | AnagramPreset 수정 |
| BlockCatalog | supporting (2단계) | 블록·파라미터 목록 | AnagramPreset 작성에 사용 |
| AnagramDevice | external system (2단계) | KosmOS ≥ 1.16, A2 지원 | 프리셋 적용 대상 |
| anagram-tone-maker | external system | MIT, 참고용 | 의존하지 않음 |

## Ontology Convergence
| Round | Gen | Field Count | Added | Modified | Removed | Similarity |
|-------|-----|-------------|-------|----------|---------|------------|
| 1  | 1 | 19 | 19 | - | - | - |
| 2  | 1 | 20 | 1 | 1 | 0 | 92.5% |
| 3  | 1 | 21 | 1 | 0 | 0 | 95.2% |
| 4  | 2 | 22 | 1 | 1 | 0 | 94.5% |
| 5  | 2 | 22 | 0 | 6 | 0 | 86.4% |
| 6  | 2 | 23 | 1 | 0 | 0 | 95.7% |
| 7  | 3 | 24 | 1 | 1 | 0 | 95.0% |
| 8  | 3 | 25 | 1 | 1 | 0 | 95.2% |
| 9  | 3 | 26 | 1 | 1 | 0 | 95.4% |
| 10 | 4 | 27 | 1 | 2 | 0 | 94.8% |
| 11 | 4 | 27 | 0 | 2 | 0 | 98.5% |
| 12 | 4 | 27 | 0 | 1 | 0 | 99.3% |
| 13 | 5 | 28 | 1 | 2 | 0 | 95.0% |
| 14 | 5 | 28 | 0 | 2 | 0 | 98.6% |
| 15 | 5 | 28 | 0 | 2 | 0 | 98.6% |
| 16 | 재개 | 29 | 1 | 3 | 0 | 94.5% |
| 17 | 재개 | 29 | 0 | 1 | 0 | 99.3% |
| 18 | 재개 | 30 | 1 | 3 | 0 | 94.7% |
| 19 | 재개 | 30 | 0 | 2 | 0 | 98.7% |

_RankingReport의 '확인 필요(측정값)'는 명세 작성 중 CabLeakGate 상태에 맞춰 설명만 고친 것이라 위 라운드별 수치에는 넣지 않았다._

## Technical Context
**greenfield. 2026-11-27에 확인한 외부 사실**
| 항목 | 내용 | 상태 |
|---|---|---|
| NAM A2 | 2026-06-02 출시(TONE3000 + S. Atkinson). Full/Lite는 같은 파일의 실행 크기(slimmable) | 확인 |
| Python 추론 | `neural-amp-modeler` v0.13.0(2026-06-02)에 slimmable WaveNet 코드. 서드파티 A2 .nam 오프라인 실행 | **미검증** |
| Anagram | KosmOS 1.16 A2 지원, 1.17 TONE3000 블록, 카탈로그 기준 v1.19.2.24. 씬 126/프리셋, 슬롯 126, 2행×12 | 확인 |
| NAM 블록 | `neural:amp`(INPUT/OUTPUT ±20 dB, 내장 EQ ±12 dB, EQPOS, SlimSize), `neural:misc`, `neural:pedal` | 확인 |
| Parametric EQ | `fil4`: HP/LP + 쉘프 2 + 파라메트릭 4, 게인 ±18 dB | 확인 |
| `anagram-tone-maker` | MIT, 2026-11-26 갱신. Python hidapi USB, 검증, audition/save, MCP, 리앰프 측정, 블록 갱신. **.nam 업로드 액션 없음** | 확인 |
| TONE3000 API | `/api/v1/tones/search`(gear·architecture·sort 등, 페이지당 ≤25, 강한 제한), 모델 단위 다운로드(사용자 토큰), OAuth PKCE / device flow, 분당 100요청, 약관 2026-11-17 | 문서 요약(서브에이전트) 기준, **미검증** — 개인 계정 client credential·검색 사용 가능 여부 미확인 |
| 미확인 주장 | "Full 5 / Lite 9 동시 적재", "1.19.1 입력 레벨 수정" | 미확인 |
| 기존 프리셋 캐비넷 IR | 체인 끝 Tone3000 Cabinet 블록(대부분 꺼짐)의 파일 `/data/user-files/irs-t3k/82871/710732.wav` | 확인 (`/home/ubuntu/Workspace/anagram-tone-maker/.claude/pedal-day.md`) |
| TONE3000 톤 82871 | Tone Junkie "TJ3 Gen 3 IR Pack (Marshall, Orange, VOX)", IR 3개: `TJ3 69Mars412 GRN 121-545`(1969 마샬 4x12, 그린백 T1221), `TJ3 70ORNG412 H30 121-545`(1970 오렌지 4x12, H30), `TJ3 66AC30 SLVR 121-545`(1966 복스 AC30 2x12, 실버벨). 마이크 SM545 + Royer 121. 라이선스 T3K(사용·결과물 공개 가능, 파일 재배포 금지) | 확인 (웹 페이지, 2026-11-28). 710732가 어느 IR인지 미확인 |
| 리그 출력 경로 | 잭 → 앰프 리턴(캐비넷 없음), XLR·헤드폰 → 인이어(체인 끝 캐비넷 포함) | 계획·미확인 (이전 세션 메모리) |

**설계서가 제안한 기술 스택 (미승인, 설계 단계에서 결정)**: Python 3.12, PyTorch / `neural-amp-modeler`, SciPy, `pyloudnorm`, NumPy, Librosa, scikit-learn(`LedoitWolf`), DuckDB/Parquet, Plotly.

**사용자 공통 개발 기준(CLAUDE.md)**: uv 환경, Python 3.12+, 타입 힌트·Pydantic, TDD, 입력 경계 검증과 조용한 대체 금지(fail-fast). R14의 "계속 진행 + 사유 기록"은 항목별 실패를 명시적으로 기록하는 방식이라 이 원칙과 충돌하지 않는다.

**출처**: [NAM A2 소개](https://www.tone3000.com/blog/introducing-neural-amp-modeler-nam-architecture-2-a2) · [A2 slimmable](https://www.tone3000.com/blog/a2-next-generation-neural-amp-modeler) · [Anagram A2 지원](https://www.notreble.com/?p=116183) · [Anagram–TONE3000 연동](https://www.tone3000.com/blog/darkglass-anagram-connects-directly-to-tone3000) · [KosmOS 1.18](https://mixdownmag.com.au/?p=80555) · [anagram-tone-maker](https://github.com/basster6/anagram-tone-maker) · [neural-amp-modeler releases](https://github.com/sdatkinson/neural-amp-modeler/releases) · [TONE3000 API](https://www.tone3000.com/api) · [TONE3000 API 약관](https://www.tone3000.com/api/terms) · [TONE3000 톤 82871](https://www.tone3000.com/tones/82871)

## Implementation Steps
_요구사항 전용 모드: 인수 조건에서 나온 상위 이정표만 적는다. 순서와 방법은 하류 설계 단계에서 정한다._
1. 미검증 가정 확인: (a) 서드파티 A2 .nam을 오프라인 48 kHz로 실행 (b) 개인 TONE3000 계정으로 검색·다운로드 API 사용(앰프 전용 후보, 풀리그, IR) (c) 기준 IR을 페달 없이 로컬 파일로 확보(#23). 안 되면 이 명세를 다시 검토.
2. 입력 수급: 로컬 폴더 + TONE3000 검색·승인·다운로드 — 아키타입 후보, Gate 0 검증 전용 풀리그 약 50개 (약관 준수).
3. Gate 0(층층이 판정, 확인 필요 목록) + Q_tech + 순위 리포트(제외·실패·확인 필요 사유), 결함 주입 회귀, Gate 0 조정(합성 양성·조정용 앰프 전용) → 채점(실제 풀리그·채점용 앰프 전용, 1회).
4. 톤 맵(두 방식), 골든 지정, 추천(방식별 상위 5 + Q_tech·거리 분해·ΔEQ + 검증 결과), 숨긴 골든 검증.
5. 로컬 HTML(모든 재생을 기준 IR로 렌더: 골든 지정, 블라인드 청취, Gate 0 확인, 진단), 청취 순위상관과 블라인드 청취(3지선다 7/10) 검증.
6. 에이전트 스킬/MCP 도구.

## Interview Transcript
<details>
<summary>Full Q&A — Stage A (19 rounds: R1~R15 5 generations, R16~R19 재개)</summary>

### Stage A — Round 1
**Q:** `anagram-tone-maker`(MIT)가 Python USB 제어, 프리셋 검증, 오디션/저장, MCP 서버, 페달 경유 측정, 블록 카탈로그 갱신을 이미 제공한다(설계서 Layer 3 배포 부분과 Layer 4 대부분). 이 프로젝트가 직접 만드는 범위는?
**A:** 설계서대로 독립 구현 (프리셋 직렬화·USB 전송까지 자체 구현, `anagram-tone-maker`는 참고만)
**Classification:** PLANNING
**Routing:** PATH 3
**Perspective:** Researcher
**Ambiguity:** 46.5% (Goal: 0.55, Constraints: 0.55, Criteria: 0.50)
**Ontology:** 19 fields | Similarity: N/A

### Stage A — Round 2
**Q:** 아키타입(예: Blues_EoB_Vocal)의 '정답 톤'은 무엇으로 정하나?
**A:** 골든 캡처는 서열화된 매핑 위에서 후보 몇 가지를 선택할 수 있도록 구현. 음반 스템은 이번 구현에서 제외. SPICE는 구현 가치가 있다고 판단되면 포함.
**Classification:** PLANNING (SPICE 부분은 DECIDE-LATER)
**Routing:** PATH 2
**Perspective:** Researcher
**Ambiguity:** 41.5% (Goal: 0.60, Constraints: 0.60, Criteria: 0.55)
**Ontology:** 20 fields | Similarity: 92.5%

### Stage A — Round 3
**Q:** 골든 캡처 지정 후 추천이 '맞았다'를 무엇으로 확인하나? (설계서는 ABX만 있고 합격선 없음)
**A:** 자동 + 청취에 연주도 선택해서 가능하게 구현
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Researcher
**Ambiguity:** 40.0% (Goal: 0.60, Constraints: 0.60, Criteria: 0.60)
**Ontology:** 21 fields | Similarity: 95.2% — Gen 1 종료

### Stage A — Round 4 (Challenge: Contrarian)
**Q:** '모든 계산을 96차원 이상에서 차원 축소 없이' 원칙. 골든이 몇 개뿐이면 고차원 거리가 잡음에 흔들려 단순 비교보다 추천이 나쁠 수 있다. 이 원칙을 어떻게 다룰까?
**A:** 둘 다 두고 선택
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Architect
**Ambiguity:** 40.0% (Goal: 0.60, Constraints: 0.60, Criteria: 0.60)
**Ontology:** 22 fields | Similarity: 94.5%

### Stage A — Round 5 (Challenge: Ontologist — 모호도 정체로 발동)
**Q:** 개념 22개를 4묶음(품질 평가 / 톤 맵·추천 / 프리셋 생성·적용 / 검증·진단)으로 정리했다. 본질은 어느 묶음인가?
**A:** 품질 평가
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Architect
**Ambiguity:** 40.0% (Goal: 0.60, Constraints: 0.60, Criteria: 0.60)
**Ontology:** 22 fields | Similarity: 86.4% (core/supporting 재분류 6건)

### Stage A — Round 6 (Challenge: Simplifier)
**Q:** 본질이 품질 평가라면, 여전히 가치 있는 가장 작은 첫 결과물은?
**A:** 품질 평가 + 톤 맵·추천
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Architect
**Ambiguity:** 40.0% (Goal: 0.60, Constraints: 0.60, Criteria: 0.60) — 3라운드 무개선, 진행 여부 제안함
**Ontology:** 23 fields | Similarity: 95.7% — Gen 2 종료

### Stage A — Round 7
**Q:** Q_tech가 순위를 맞게 매기는지 무엇으로 확인하나? (원본 리앰핑 파일이 없어 정답 점수가 없음, 수치는 제안값)
**A:** 결함 주입 + 청취 둘 다 (결함 변형이 원본보다 낮은 비율 ≥ 95%, 10~20개 청취 순위상관 ≥ 0.6 — 제안값 수용)
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Researcher
**Ambiguity:** 40.0% (Goal: 0.60, Constraints: 0.60, Criteria: 0.60 — 1차 0.70, 감사 0.60)
**Ontology:** 24 fields | Similarity: 95.0%

### Stage A — Round 8
**Q:** 첫 결과물이 다룰 프로파일은 얼마나 되고, 평가에 얼마나 기다릴 수 있나?
**A:** 수 시간 허용 가능하고, 최초 톤 맵을 구축할 때는 TONE3000 API로 대표 프로파일들을 다운받아 평가할 필요 있음.
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Researcher
**Ambiguity:** 40.0% (Goal: 0.60, Constraints: 0.60 — 1차 0.70, 감사 0.60, Criteria: 0.60)
**Ontology:** 25 fields | Similarity: 95.2%

### Stage A — Round 9
**Q:** TONE3000 약관은 '대량 다운로드·캐싱 금지, 사용자가 요청할 때만 다운로드', 검색은 강하게 제한(분당 100요청). 최초 톤 맵용 대표 프로파일은 어떻게, 아키타입당 몇 개 받나?
**A:** 자동 검색 + 목록 승인 (아키타입당 최대 20개)
**Classification:** PLANNING
**Routing:** PATH 3
**Perspective:** Researcher
**Ambiguity:** 37.0% (Goal: 0.60, Constraints: 0.70, Criteria: 0.60)
**Ontology:** 26 fields | Similarity: 95.4% — Gen 3 종료

### Stage A — Round 10
**Q:** 첫 결과물에서 추천을 어떻게 요청하고 결과는 어디서 보나? (본문: TS 앱 + 자체 LLM / 메모: Python 코어 + 스킬/MCP. 블라인드 청취에는 화면 필요)
**A:** 스킬/MCP 대화 + 로컬 화면
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Architect
**Ambiguity:** 35.5% (Goal: 0.60, Constraints: 0.75, Criteria: 0.60)
**Ontology:** 27 fields | Similarity: 94.8% — 10라운드 소프트 경고, 계속 진행

### Stage A — Round 11
**Q:** A1(구형), 페달 캡처, 캐비넷 포함(풀리그), 48 kHz가 아닌 모델이 섞여 들어오면?
**A:** A2 앰프 전용만 평가 (나머지는 리포트에 '제외(사유)')
**Classification:** PLANNING
**Routing:** PATH 3
**Perspective:** Architect
**Ambiguity:** 35.5% (Goal: 0.60 — 1차 0.70, 감사 0.60, Constraints: 0.75, Criteria: 0.60)
**Ontology:** 27 fields | Similarity: 98.5%

### Stage A — Round 12
**Q:** R3의 '실제 연주 검증'과 R6의 '1단계 페달 적용 제외'가 충돌하고, .nam을 페달에 올리는 공개 방법도 없다. 1단계에서 연주 검증은?
**A:** 다음 단계로 미룸
**Classification:** PLANNING
**Routing:** PATH 3
**Perspective:** Architect
**Ambiguity:** 30.0% (Goal: 0.70, Constraints: 0.80, Criteria: 0.60)
**Ontology:** 27 fields | Similarity: 99.3% — Gen 4 종료

### Stage A — Round 13
**Q:** 남은 합격선 수준은? (Gate 0은 TONE3000 gear 라벨로 검증, 추천은 숨긴 골든 찾기와 블라인드 청취)
**A:** 보통(설계서 수준) — Gate 0 검출 ≥ 98%·오탈락 ≤ 5%, 숨긴 골든 상위 5위 안 ≥ 70%, 청취 10회 중 7회
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Researcher
**Ambiguity:** 30.0% (Goal: 0.70, Constraints: 0.80, Criteria: 0.60) — 당시 보고 27.0%(Criteria 0.70)를 명세 검토에서 정정: Gate 0 양성 표본 충돌, 청취 '통과' 미정
**Ontology:** 28 fields | Similarity: 95.0%

### Stage A — Round 14
**Q:** 수 시간짜리 평가 도중 문제가 생기면(읽을 수 없는 .nam, TONE3000 API 오류·제한)? 골든 없는 아키타입은 공통으로 '추천 불가 + 지정 안내'.
**A:** 계속 진행 + 사유 기록
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Seed-Closer
**Ambiguity:** 26.0% (Goal: 0.80, Constraints: 0.80, Criteria: 0.60) — 당시 보고 20.0%(Criteria 0.80), 같은 사유로 정정
**Ontology:** 28 fields | Similarity: 98.6%

### Stage A — Round 15
**Q:** 요구사항 요약 10항목 중 미확인 4개 확인 — ① 아키타입 6개로 시작, 사용자 추가·수정 가능 ② 추천 결과는 방식별 상위 5 + Q_tech·거리 분해·ΔEQ 제안값 ③ 개인용, 받은 모델·측정 결과는 로컬에만 ④ 이 Linux(WSL2)에서 실행, 1단계는 페달 불필요
**A:** 모두 맞음
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Seed-Closer
**Ambiguity:** 19.0% (Goal: 0.90, Constraints: 0.90, Criteria: 0.60) — 당시 보고 13.0%(Criteria 0.80), 같은 사유로 정정
**Ontology:** 28 fields | Similarity: 98.6% — Gen 5 종료, 5세대 상한으로 강제 수렴(HARD_CAP)

### Stage A — Round 16 (재개 — 5세대 상한 이후 사용자 요청)
**사용자 요청:** "특히 캐비넷은 구조 밖 실물 캐비넷을 전제로 하는데 어떻게 톤을 평가하고 레퍼런스 맵을 구축해? 고정 캐비넷 시뮬을 하나 정해놓고 해야해?"
**질문 전 분석:** Gate 0은 원출력에서 판정한다. 골든과 후보가 모두 앰프 전용이라 공통 캐비넷 몫은 dB 특징의 차이와 마할라노비스 거리에서 지워지므로, 계산에는 고정 캐비넷 시뮬이 필요 없다. 앰프 전용 원음은 귀로 판단할 수 없으므로 청취에만 하나 고정한다. 질문 전 재감사: Goal 0.90 → 0.80(⚠ 회귀 — 톤을 어떤 소리로 판단하는지 미정의), 모호도 23.0%.
**Q:** 귀로 판단하는 단계(골든 지정, Q_tech 청취 순위, 블라인드 청취)의 기준 캐비넷을 무엇으로 고정할까? (실물 캐비넷 IR / 인이어용 IR / 범용 표준 IR / 실물 리그로 직접 청취. 어느 쪽이든 'IR 청취 합격 ≠ 실물 캐비넷 보증'을 한계로 기록)
**A:** "범용 표준 IR 고정. 기존 프리셋 마지막에 off 되어있는 캐비넷 시뮬 참고해서 결정할 것. 흔히 볼 수 있는 마샬 캐비넷, 그린백 4방 캐비넷으로 고정하는 게 실제와 가까울 것으로 생각됨."
**확인 (PATH 3):** 기존 프리셋 체인 끝 캐비넷 블록의 파일 `irs-t3k/82871/710732.wav` → TONE3000 톤 82871 = Tone Junkie "TJ3 Gen 3 IR Pack (Marshall, Orange, VOX)". 마샬 4x12 그린백 IR `TJ3 69Mars412 GRN 121-545`가 들어 있다. 710732 매핑은 미확인이라 요구사항은 IR 종류로 적고 파일은 1순위 후보로 둔다(#23).
**Classification:** PLANNING
**Routing:** PATH 3
**Perspective:** Researcher
**Ambiguity:** 19.0% (Goal: 0.90, Constraints: 0.90, Criteria: 0.60) — 회귀 해소
**Ontology:** 29 fields | Similarity: 94.5%

### Stage A — Round 17
**Q:** 블라인드 청취(합격선 10회 중 7회)에서 1회 시행과 '통과'의 정의는? (3지선다 7/10: 우연 ≈ 2.0% / 2지선다 7/10: 우연 ≈ 17.2% / 2지선다 + 합격선 강화 / ABX 식별)
**A:** 3지선다, 10회 중 7회 — 골든 X를 듣고 보기 3개(추천 1위 + 대조 2개) 중 X에 가장 가까운 것을 고르면 통과. 기준 IR·같은 DI·음량 맞춤·이름과 순서 숨김·골든 제외
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Researcher
**Ambiguity:** 19.0% (Goal: 0.90, Constraints: 0.90, Criteria: 0.60 — 1차 0.75, 감사 0.60: #21·#5 남음)
**Ontology:** 29 fields | Similarity: 99.3%

### Stage A — Round 18
**Q (1차):** Gate 0 검증에 필요한 캐비넷 포함(양성) 표본을 어떻게 확보하나? (실제 풀리그 / 실제 + 합성 / 합성만)
**A:** 설명 요청 — "이 단계 자세히 설명해봐. 캐비넷 포함 검출을 엄밀하게 해야 다음 단계 평가가 공정해지는 거야? 50개 이상 필요한 이유는 뭐야?"
**설명:** 놓치면 캐비넷이 고역 결함을 가려 Q_tech가 부풀고 순위가 불공정해진다. 잘못 빼면 어두운 앰프 전용 톤이 불리해진다. TONE3000 경로는 gear=amp로 미리 거르므로 라벨 오기재만 잡고, 라벨 없는 로컬 파일에서 역할이 크다. 98%는 '50개 중 놓침 ≤ 1'이 성립하는 최소 표본이고, 49/50의 95% 신뢰 하한은 약 91%다(98%를 보장하려면 무결점 약 150개).
**Q (2차):** 같은 질문 (실제 50 / 실제 20 / 실제 50 + 합성 / 합성만)
**A:** 설명 요청 — "앰프+캡 프로필 50개의 특성을 비교해서 캠 포함 프로필인지 확인하겠다는 거지? 이 방법이 가장 적합해?"
**설명:** 판정은 신호 규칙이고 다른 프로파일과 비교하지 않는다. 50개는 규칙을 채점하는 시험지다. 판정 방식(신호 규칙 / 라벨 / 유사도 비교 / 학습 분류기 / 청취)을 비교해 층층이 판정을 추천하고, 같은 표본으로 조정·채점하지 않도록 분리를 제안했다.
**Q (3차):** Gate 0 판정과 검증은? (층층이 + 실제 50 / 층층이 + 실제 20 / 층층이 + 수치 합격선 없음 / 합성만 채점)
**A:** 층층이 + 실제 50개 — 라벨·메타데이터 → 신호 규칙 → 엇갈림·경계는 청취 확인. 임계값은 합성 양성·앰프 전용 분포로 조정하고, 검증 전용 풀리그 약 50개로 마지막에 한 번 채점(놓침 ≤ 1/50, 오탈락 ≤ 5%)
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Architect
**Ambiguity:** 19.0% (Goal: 0.90, Constraints: 0.90, Criteria: 0.60 — 1차 0.75, 감사 0.60: #5 남음)
**Ontology:** 30 fields | Similarity: 94.7%

### Stage A — Round 19 (Seed-Closer)
**Q:** 추천 자동 검증(숨긴 골든 상위 5위 안 ≥ 70%)과 블라인드 청취(7/10)를 두 매칭 방식에 어떻게 적용하나? (하나 이상 통과 + 전체 풀 / 둘 다 통과 + 전체 풀 / 하나 이상 통과 + 아키타입 풀. 상위 5위의 우연 확률: 전체 ≈ 4%, 아키타입 20개 25%)
**A:** 하나 이상 통과, 전체 풀 — 두 방식 모두 자동 측정·보고. 자동과 청취를 모두 통과한 방식이 하나 이상이면 합격. 청취는 자동을 통과한 방식만 각 10회. 후보 풀 = 전체 라이브러리 − 기준 골든. 골든 1개 아키타입 제외, 시행 < 10이면 판정 불가 + 골든 추가 안내. 미통과 방식은 '검증 미통과' 표시
**Classification:** PLANNING
**Routing:** PATH 2
**Perspective:** Seed-Closer
**Ambiguity:** 13.0% (Goal: 0.90, Constraints: 0.90, Criteria: 0.80) — Gate A·B 통과
**Ontology:** 30 fields | Similarity: 98.7%
**승인으로 함께 확정한 기본값 (2026-11-28):** ① Gate 0 오탈락도 조정용·채점용 앰프 전용을 나눠 채점(채점용 ≥ 20) ② '확인 필요'는 결정 전까지 점수·순위·톤 맵에서 제외 ③ 라벨을 가린 채점 ④ 기준 IR은 종류로 적고 파일은 #23 후보 ⑤ "캐비넷 투영 불필요"로 표현, 가중·정규화는 #22 ⑥ 인이어 경로는 계획·미확인 ⑦ 검증용 다운로드의 약관 해석은 미검증 가정 2·위험에 포함

</details>

## Stage A Score History
| Round | Goal | Constraints | Criteria | Context | Ambiguity | Regressions |
|-------|------|-------------|----------|---------|-----------|-------------|
| 0 (설계서 기준) | 0.55 | 0.50 | 0.50 | N/A | 48.0% | none |
| 1  | 0.55 | 0.55 | 0.50 | N/A | 46.5% | none |
| 2  | 0.60 | 0.60 | 0.55 | N/A | 41.5% | none |
| 3  | 0.60 | 0.60 | 0.60 | N/A | 40.0% | none |
| 4  | 0.60 | 0.60 | 0.60 | N/A | 40.0% | none |
| 5  | 0.60 | 0.60 | 0.60 | N/A | 40.0% | none |
| 6  | 0.60 | 0.60 | 0.60 | N/A | 40.0% | none |
| 7  | 0.60 | 0.60 | 0.60 | N/A | 40.0% | none |
| 8  | 0.60 | 0.60 | 0.60 | N/A | 40.0% | none |
| 9  | 0.60 | 0.70 | 0.60 | N/A | 37.0% | none |
| 10 | 0.60 | 0.75 | 0.60 | N/A | 35.5% | none |
| 11 | 0.60 | 0.75 | 0.60 | N/A | 35.5% | none |
| 12 | 0.70 | 0.80 | 0.60 | N/A | 30.0% | none |
| 13 | 0.70 | 0.80 | 0.60 | N/A | 30.0% | none (정정: 당시 0.70 / 27.0%) |
| 14 | 0.80 | 0.80 | 0.60 | N/A | 26.0% | none (정정: 당시 0.80 / 20.0%) |
| 15 | 0.90 | 0.90 | 0.60 | N/A | 19.0% | none (정정: 당시 0.80 / 13.0%) |
| 16 (질문 전 재감사) | 0.80 | 0.90 | 0.60 | N/A | 23.0% | ⚠ Goal 0.90 → 0.80 (톤을 판단하는 청취 영역 미정의) |
| 16 | 0.90 | 0.90 | 0.60 | N/A | 19.0% | 해소 |
| 17 | 0.90 | 0.90 | 0.60 | N/A | 19.0% | none |
| 18 | 0.90 | 0.90 | 0.60 | N/A | 19.0% | none |
| 19 | 0.90 | 0.90 | 0.80 | N/A | 13.0% | none |

