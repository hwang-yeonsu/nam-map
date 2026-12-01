---
name: nam-map
description: NAM A2 프로파일 품질 평가(Gate 0·Q_tech)와 아키타입 톤 추천을 `uv run nam-map` CLI로 수행한다. "Twin 같은 클린 톤 추천", "이 라이브러리 품질 평가", "골든 지정", "TONE3000 후보 검색" 같은 요청에 쓴다.
---

# nam-map 스킬

엔진은 `uv run nam-map …` CLI다. 엔진 안에는 LLM 호출이 없다 — 자연어 해석은 이 스킬(에이전트) 몫이고, 엔진에는 정해진 하위 명령과 인자만 넘긴다.

## 1. 자연어 → 아키타입

| 요청에 나오는 말(예) | 아키타입 |
|---|---|
| 펑크, 글래시 클린, Cory Wong, Nile Rodgers, Fender Twin, Blackface | `Clean_Glassy_Funk` |
| 블루스, 엣지 오브 브레이크업, John Mayer, Robben Ford, Dumble, Two-Rock | `Blues_EoB_Vocal` |
| 플렉시, 빈티지 마샬, Hendrix, 초기 EVH, Super Lead 1959 | `Vintage_Plexi_Roar` |
| 80년대 하드록 크런치, Slash, JCM800 | `80s_HardRock_Crunch` |
| 90년대 프로그·스래시, Metallica, Petrucci, Mark IIC+ | `90s_Prog_Thrash_Tight` |
| 모던 젠트, 메탈코어, Periphery, 5150 III, Revv | `Modern_Djent_Surgical` |

- 사용자가 추가한 아키타입은 `uv run nam-map archetype list`로 확인해 표에 더해 판단한다.
- 둘 이상에 걸치거나 어디에도 맞지 않으면 **추측하지 말고 되묻는다**(후보 2~3개 제시). 새 아키타입이 필요하면 `archetype add <이름> <설명>`을 제안하고, 사용자가 동의한 뒤에만 실행한다.

## 2. 명령

| 목적 | 명령 |
|---|---|
| 라이브러리 평가(증분) | `uv run nam-map evaluate local/t3k/neural-models-t3k` |
| 조정(순서 고정) | `gate0 calibrate` → `qtech calibrate` |
| 결함 회귀(결함 검사의 검증) | `defects run` |
| 추천(요구사항 기준 서열) | `recommend <아키타입> [--top N]`(JSON: `archetype`·`terms`·`stale`·`rows[{rank, profile_id, label, tier, fit, why, defects, golden}]`). 화면은 `/archetypes`의 아키타입 탭. 서열 = 의미 등급(핵심 > 계열 > 약함) → 소리 점수(설계서 서명 중 잴 수 있는 항목의 후보 내 백분위 평균). 등급은 에이전트가 캡처 이름·회로 계보를 해석(검색 포함)해 달고 `tags import <json>`으로 넣는다: `{profile_id: {"label": 보이는 이름, "tags": [{"archetype", "tier", "why"}]}}`(통째로 바꾼다, 한 캡처가 여러 아키타입에 있어도 된다). 캡처별 판정 목록은 `local/`에만 둔다 |
| 골든 표시 | `set-reference-ir <wav>` 후 `archetype golden <아키타입> <hash>`(화면에서는 서열 줄의 버튼). 골든은 추천에서 듣고 고른 캡처의 표시(즐겨찾기)다 — 추천 계산에 쓰지 않고 목록에서 빠지지 않는다. 지정은 사람이 듣고 한다 |
| 로컬 화면(청취·결정) | `set-di <wav>`(기본 DI 클립) 후 `serve` → `http://127.0.0.1:8765/`. `local/di/`의 다른 48 kHz mono WAV는 각 화면의 'DI 클립'에서 골라 듣는다. Gate 0 화면의 '기준 예시'는 `local/gate0_reference/`의 `amp/*.nam`(앰프 전용 캡처)·`amp_cab/*.nam`(풀 리그 캡처 — Amp + Cab)·`cab_ir/*.wav`(선택 — 이름순 첫 파일을 앰프 전용 캡처에 한 번 더 걸어 합성)에서 읽는다. 두 폴더에서 이름이 같은 파일은 같은 앰프로 보고 한 카드에 묶는다(이름순). 이 폴더는 라이브러리 경로 밖에 둔다(점수·추천에 들지 않는다) |
| 리포트(집계만) | `report --out <파일.md>`(기본 경로 없음) |
| TONE3000 | `t3k search --query … --archetype … --candidates <file>` → **사용자 승인** → `t3k approve --candidates <file>` → `t3k download --candidates <file>` |

## 3. 규칙

- `recommend`의 `rows`가 비어 있으면 그 아키타입 태그가 붙은 캡처가 라이브러리에 없다. 추천을 지어내지 말고 태그가 필요하다고 그대로 전한다(`tags import`). 골든이 없어도 추천은 나온다.
- 골든 지정·Gate 0 확인 필요 결정은 **사람이 듣고** 한다. 에이전트가 대신 답하지 않는다.
- 결함 검사는 엔진이 한다(청취 없음). 측정값이 선 이상인 캡처는 순위와 점수 없이 서열 끝에 나오고 골든으로 지정할 수 없다. 지정이 거부되면 오류에 나온 지표 이름을 그대로 전한다.
- 다운로드: `t3k approve --candidates <file>`은 사용자가 후보 목록을 직접 확인한 뒤, 사용자가 실행하거나 명시적으로 허락했을 때만 한다. 승인 없이 `t3k download`를 부르지 않는다(엔진도 막는다). 후보는 아키타입당 최대 20개.
- 한 화면의 재생은 모두 그 화면에서 고른 DI 클립 하나로 한다.
- 기준 IR이 설정되지 않았으면 청취 관련 명령은 에러다. 아무 IR로나 대신하지 않는다. 기준 IR 1순위인 69Mars412 GRN은 톤 82871의 710732다(#23 — TONE3000 공개 톤 페이지의 모델 ID 기준이며, 파일 바이트 대조는 못 했다).
- 모델·IR·모델별 결과는 `local/`에만 둔다. 사용자에게 보여 주는 것은 괜찮지만, 커밋·PR에는 집계만 넣는다.

## 4. 결과 요약 규칙

- 추천: 후보마다 순위·이름·등급·소리 점수(`fit`)·등급의 근거(`why`)를 한 줄로, 골든이면 표시한다. 순서는 등급이 먼저, 그다음 점수다. 점수에 쓴 서명 항목(`terms`)을 함께 말하고, 점수는 귀로 확인하지 않은 값이라고 밝힌다.
- 결함 캡처(`rank`가 null)는 걸린 지표와 함께 따로 말한다. `stale`이 0이 아니면 라이브러리에서 빠져 건너뛴 태그 수를 말한다.
- 리포트의 상태(통과 / 미통과 / 미검증(사용자 필요) / 폐기(사용자 결정))는 그대로 옮긴다. "미검증"이나 "폐기"를 통과로 바꿔 말하지 않는다.
- 제외·실패·확인 필요 항목은 개수와 사유를 함께 말한다.
