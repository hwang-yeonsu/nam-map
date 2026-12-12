> [!CAUTION]
> **Deprecated** — 대신 TONE3000의 [Search by Audio(tone2vec)](https://www.tone3000.com/blog/search-by-audio-tone2vec)을 쓰세요.

# nam-map

[English](README.md) | **한국어**

**NAM A2 앰프 캡처 수백 개를 같은 시험 신호로 재고, 말로 고른 톤 아키타입(예: "Slash의 80년대 크런치")의 요구사항에 가까운 순서로 세우는 로컬 도구다.** 고른 캡처는 Darkglass Anagram 페달에 넣고, 그 캡처로 기타 프리셋을 짜는 단계로 넘어간다.

![NAM 캡처 624개의 소리 지도(UMAP 3D)](docs/img/umap3d.jpg)

<sub>캡처 624개의 feature 96개를 UMAP으로 3차원에 펼친 그림이다(2026-12-09 일회 분석). 색은 캡처마다 가장 강한 아키타입 태그, 빛 번짐은 기준 앰프 등급이다. 순위 계산과 웹 화면에는 쓰지 않는다.</sub>

## 한 일

- **재기:** 캡처마다 합성 시험 신호를 넣어 feature 96개를 재고, 그것으로 Metric 19개를 계산했다.
- **거르기:** 캐비넷까지 담긴 캡처와 심하게 망가진 캡처를 추천에서 뺐다.
- **줄 세우기:** 아키타입마다 의미 등급(이름·회로 계보)으로 먼저 나누고, 같은 등급 안에서는 소리 점수로 세운다.
- **듣기·넘기기:** 모든 캡처를 같은 조건으로 들어 보는 웹 화면을 만들고, 고른 캡처를 페달과 프리셋 단계로 넘긴다.

2026-12-12 작성자 로컬 기준: 캡처 870개(104톤) 중 앰프 캡처 624개를 쟀고, 추천 대상은 606개, 아키타입은 10개다.

## 화면

2026-12-12 작성자 로컬 상태 그대로라 실제 캡처 이름과 점수가 보인다. 재생은 모두 DI 클립 → 캡처 → 기준 캐비넷 IR(TJ3 69Mars412 GRN 121-545, 마샬 4x12 그린백) → −25 LUFS를 거친다.

<table>
<tr>
<td width="50%"><img src="docs/img/archetypes.png" alt="추천 화면"><br><b>추천</b> — 아키타입별 순위 표. 칸은 항목별 후보 중 위치(%), 점수는 그 평균이다.</td>
<td width="50%"><img src="docs/img/library.png" alt="라이브러리 화면"><br><b>라이브러리</b> — 캡처 현황, Metric 하나의 아키타입별 분포, 파일 표.</td>
</tr>
<tr>
<td><img src="docs/img/gate0.png" alt="캐비넷 확인 화면"><br><b>캐비넷 확인</b> — 엔진이 가르지 못한 캡처를 기준 예시와 비교해 듣고 정한다.</td>
<td><img src="docs/img/guide.png" alt="안내 화면"><br><b>안내</b> — 사람·엔진·에이전트가 각자 할 일과 순서.</td>
</tr>
</table>

## 흐름 — Claude에게 말하면 페달까지

```mermaid
flowchart LR
  A["요청<br/>'80년대 하드록 크런치'"] --> B["Claude + nam-map 스킬<br/>말 → 아키타입"]
  B --> C["순위<br/>요구사항에 가까운 순서"]
  C --> D["웹 화면에서<br/>듣고 고르기"]
  D --> E["캡처 정보 넘기기"]
  E --> F["페달에 모델 넣기"]
  E --> G["프리셋 짜기<br/>anagram-tone-maker"]
  F --> G
```

1. **요청:** Claude Code에 "Slash 같은 80년대 하드록 크런치 톤 찾아 줘"처럼 말하면, [nam-map 스킬](.claude/skills/nam-map/SKILL.md)이 아키타입(`80s_HardRock_Crunch`)으로 바꾼다. 말 해석은 에이전트 몫이고, 엔진 안에는 LLM 호출이 없다.
2. **추천:** 엔진이 순위를 내고, Claude가 위쪽 캡처를 등급 근거·소리 점수와 함께 보여 준다. 사용자는 웹 화면에서 들어 보고 마음에 든 캡처에 골든(즐겨찾기)을 붙인다.
3. **페달에 넣기:** WSL에서 USB로 모델 파일을 페달의 TONE3000 자리에 넣는다. Darkglass Suite가 보내는 순서를 따랐다(페달 실기는 아직).
4. **프리셋:** [anagram-tone-maker](https://github.com/basster6/anagram-tone-maker)(MIT)로 기타용 전체 체인(게이트 → 컴프 → 드라이브 → NAM → EQ → 모듈레이션 → 딜레이 → 리버브)을 짠다. 앰프 리턴으로 보내므로 캐비넷·IR 블록은 넣지 않는다. nam-map은 캡처 선택과 전달까지만 하고, NAM 블록 Output은 기본값 0 dB로 넘긴다.

## 왜 만들었나

- **캡처는 많고 다 들어 볼 수 없다.** 같은 앰프를 여러 사람이 다른 세팅으로 떴고, 이름·메타데이터·녹음 크기·입력 기준이 제각각이다.
- **이 리그에는 앰프 전용 캡처만 맞는다.** 체인이 기타 → Anagram → 진공관 인헨서 → 진짜 앰프의 리턴 → 진짜 캐비넷이라, 캐비넷까지 담긴 캡처는 캐비넷이 두 번 걸린다.
- **추천은 '닮은 캡처 찾기'가 아니라 '요구사항에 가장 가까운 순서'다.** 좋은 캡처 하나(골든)와의 거리로 찾는 방식은 1단계에서 구현했다가 버렸다([서열화 계보](#서열화-계보)). 넣는 것은 말로 고른 아키타입이다. 예를 들어 "JCM800 같은 크런치"는 `80s_HardRock_Crunch`이고, 요구사항은 기준 앰프(Marshall JCM800 2203, 부스트)와 아키타입 특징(어퍼미드가 두드러짐, 팜뮤트 저역이 빨리 끊겨 단단함)이다. 골든은 즐겨찾기 표시라 계산에 쓰지 않는다.

## 요구사항에 가까운 순서를 찾는 법

순위는 **의미 등급 → 소리 점수 → 이름** 순이고, 그 앞에서 추천에 들 수 없는 캡처를 거른다.

```mermaid
flowchart LR
  S["합성 시험 신호"] --> N["NAM A2 캡처<br/>1.0 서브모델"]
  N --> F["feature 96개"]
  F --> M["Metric 19개"]
  M --> T["아키타입 특징<br/>Metric + 방향"]
  T --> P["항목별<br/>후보 중 위치(%)"]
  P --> Q["소리 점수<br/>= 평균"]
```

### 1. 재기

NAM A2 파일(`SlimmableContainer`)의 서브모델 두 개(max_value 0.5·1.0)를 모두 재고, 순위는 1.0 값으로 낸다(0.5 ≈ Lite, 1.0 ≈ Full로 추정). 신호는 48 kHz·고정 시드로 코드에서 합성하고, 처음 수용장 6,347 샘플의 출력은 버린다.

| 신호 | 내용 | 쓰는 곳 |
|---|---|---|
| 사인 109 Hz | −30·−20·−10·−3 dBFS | 배음(S_harm) |
| 잡음 | −12 dBFS RMS, 20 Hz~18 kHz | 전달함수(S_lin) |
| S1 사인 443·1249·2633 Hz | −6 dBFS | 결함(에일리어싱) |
| S2 무음 2초 + 잡음 버스트 2초 + 꼬리 1초 | 버스트 −18 dBFS RMS | 캐비넷 확인, 결함(링잉) |
| S3 Karplus-Strong 기타 줄 | single·chord·palm, −42~0 dBFS 3 dB 간격 15단계 | 다이내믹·터치, 결함(꼬리 끊김) |

| feature 묶음(설계서 §4.2) | 개수 | 무엇 |
|---|---|---|
| S_harm | 36 | 사인 4레벨 × H2~H10 크기(H1 대비 dB) |
| S_dyn | 16 | 4대역 × 어택 파고율·팜뮤트 감쇠 시간·처짐 회복·압축 곡률 |
| S_touch | 12 | 주법 3개 × 왜곡 기울기·소리 중심 이동·클린업 잔차·찌그러지기 시작하는 세기 |
| S_lin | 32 | ERB 32밴드 전달함수(출력 dB − 입력 dB) |

크기는 두 군데서 맞춘다. 입력: `.nam`에 `input_level_dbu`가 있으면 특징 신호를 `12 − input_level_dbu` dB 옮겨 12 dBu 기준으로 친다. 이 값은 측정 대상 624개 중 233개에만 있어 나머지 391개는 같은 dBFS로 치므로, 소리 점수에는 둘이 섞여 있다. 캐비넷 확인과 결함 지표는 맞추지 않은 출력으로 잰다. 출력: 라우드니스를 맞추는 이득을 곱한 뒤 재고, 주파수 Metric은 100 Hz~6 kHz 평균을 빼서 모양만 본다.

### 2. 거르기

| 단계 | 어떻게 | 2026-12-12 로컬 |
|---|---|---|
| 입력 범위 | `gear_type`이 amp·amp_cab인 캡처만 잰다 | 870개 중 624개, 246개 뺌(페달 234·스튜디오 10·종류 없음 2) |
| 캐비넷 확인 | S2 버스트 원출력의 5.5~14 kHz 기울기가 기준보다 가파르거나 0.4~4 ms 켑스트럼 피크가 기준보다 크면 캐비넷 포함. 라벨과 어긋나거나 경계 근처면 사람이 듣고 정한다 | 캐비넷 포함 12개(모두 사람이 정함) |
| 결함 검사 | 에일리어싱(`asr_db`)·링잉(`ring_peak_db`)·꼬리 끊김(`tail_dropout_ratio`) 중 하나라도 선 이상이면 뺀다 | 6개 |

- **캐비넷 확인 기준**(θ_slope −17.82 dB/oct, θ_cep 42.56 dB)은 톤 단위로 고정한 조정용 절반(2026-11-28, 205개·16톤)에서 앰프 전용 오탈락 2.5% 이하로 정했다. 같은 날 예비 채점(라벨 기준 잠정)은 두 기준을 모두 넘지 못했다(앰프 전용 오탈락 6.2% > 5%, 로컬 풀 리그 16개 검출 0%). 실제 풀 리그 약 50개로 하는 채점은 아직이라 검출률은 모른다.
- **결함 선**은 일부러 심은 가장 강한 결함이 채점용 절반 29개에 낸 지표값의 최솟값이다. 조정용 절반 217개에서는 가장 강한 주입을 93.5~99.1% 잡았고, 원본은 4개가 걸렸다.
- **기술 품질 점수(Q_tech)는 순위에 쓰지 않는다.** 사실상 에일리어싱 하나로 움직였고 귀로 매긴 순위와도 맞지 않아(순위상관 0.396) 참고로만 보인다.

### 3. 의미 등급

Claude(에이전트)가 캡처 이름(TONE3000 톤 제목·모델 이름)과 회로 계보를 읽고 매긴다: **기준 앰프**(아키타입에 적힌 회로 그 자체) > **같은 계열**(그 회로를 이은 모델이나 그 앰프로 알려진 아티스트 톤, 근거는 웹 검색으로 확인) > **일부만 맞음**(이름이나 소리 중 일부만). 엔진은 숫자만 재고 어떤 앰프인지 모른다.

한 캡처가 여러 아키타입에 들 수 있고, 근거 한 줄이 화면에 보인다. 태그는 사용자 동의를 받고 넣는다. 2026-12-12 로컬: 604개 판정, 564개에 태그 1,040개(기준 앰프 357·같은 계열 330·일부만 맞음 353), 40개는 어디에도 맞지 않음, 8개는 미판정.

### 4. 소리 점수와 줄 세우기

- **아키타입 특징**은 아키타입마다 고른 Metric과 방향(높을수록 / 낮을수록 맞음)이고, **후보**는 그 태그가 있고 캐비넷 확인을 통과하고 결함이 없는 캡처다.
- **후보 중 위치** = `100 × rank(값 × 방향) / n`(동점은 평균 순위, 가장 잘 맞는 후보가 100). Metric마다 단위(dB·log10 초·%)가 달라 위치로 바꾼다. **소리 점수**는 그 평균이다.
- **줄 세우기:** 등급이 먼저라 기준 앰프 캡처는 점수와 상관없이 같은 계열보다 위다. 같은 등급 안에서는 점수, 그다음 이름 순이다. 결함 캡처는 목록 끝에 따로, 특징이 없는 아키타입(Tweed, Pop)은 등급 → 이름 순이다.
- **기준 앰프 우위:** 항목마다 기준 앰프 캡처가 이 태그가 없는 캡처보다 그 방향으로 앞설 확률(동점은 반)을 보인다. 50%면 그 항목이 기준 앰프를 가려내지 못한다.

특징은 설계서 §4.3의 서명 6개에서 시작해 실측으로 고쳤다. 2026-12-02에 세 항목을 뒤집었고(Funk `air`, Plexi `drive_slope`, Djent `palm_low`), 2026-12-09~10에 새 기준 앰프 톤으로 다시 검정해 Clean `air`를 되돌리고 3개(`palm_upmid`·`palm_high`·`touch_chord`)를 더했다. 판정 규칙은 계산 전에 고정했고, 기준 앰프는 이름만으로 정해 소리 점수와 순환하지 않게 했다.

## Metric 19개

계산은 [`ranking.descriptors`](src/nam_map/ranking.py)에 있다.

| Metric | 계산 | 뜻 |
|---|---|---|
| `thd-30`·`thd-20`·`thd-10`·`thd-3` | 109 Hz 사인을 그 레벨(dBFS)로 넣었을 때 H2~H10 전력 합(H1 대비 dB) | 클수록 많이 깨진다 |
| `thd_max` | 위 네 값 중 최댓값 | 네 레벨 중 가장 큰 왜곡 |
| `drive_slope` | `thd-10` − `thd-30` | 세게 칠수록 왜곡이 느는 정도 |
| `even_odd-20`·`even_odd-10` | 그 레벨에서 짝수차(H2·4·6·8·10) 전력 합 − 홀수차(H3·5·7·9) 전력 합(dB) | 클수록 짝수차 배음이 우세하다 |
| `even_odd_avg` | 위 두 값의 평균 | |
| `palm_low`·`palm_upmid`·`palm_high` | S3 팜뮤트(−24 dBFS 이상)의 60~250·1k~4k·4k~12k Hz 대역 포락선 감쇠 시정수, log10(초) | 작을수록 그 대역이 빨리 끊긴다 |
| `touch_chord` | 100 × (2^c − 1). c는 코드 주법 출력의 스펙트럼 중심(50 Hz~12 kHz)을 log2로 잰 값의 레벨 기울기(oct/dB) | 1 dB 세게 칠 때 소리 중심이 오르는 %. 음수면 어두워진다 |
| `low`·`lowmid`·`mid750`·`upmid`·`bite`·`air` | S_lin 전달함수에서 100 Hz~6 kHz 평균을 뺀 모양을 대역별로 평균한 값(dB). 대역은 60~150·300~630·620~1000·1500~3400·2500~4300·6000~11500 Hz이고, ERB 밴드 중심으로 고른다 | 응답 모양 |

## 아키타입 10개

처음 6개의 특징은 코드의 시작값([`archetypes._SEED_SIGNATURES`](src/nam_map/archetypes.py))이고, 4개는 사용자 동의로 더했다. 표는 2026-12-12 작성자 로컬 상태(`local/state`, 커밋하지 않음)다. 후보는 태그가 있고 캐비넷 확인을 통과한 캡처 수(결함 포함)다.

| 아키타입 | 예 | 기준 앰프 | 아키타입 특징(↑ 높을수록 · ↓ 낮을수록) | 후보 |
|---|---|---|---|---|
| Clean Glassy Funk | Cory Wong, Nile Rodgers | Fender Twin / Blackface Deluxe | `thd_max`↓ `lowmid`↓ `air`↑ `palm_upmid`↓ | 113 |
| Blues EoB Vocal | John Mayer, Robben Ford | Dumble ODS / Two-Rock Custom | `even_odd_avg`↑ `drive_slope`↑ `mid750`↑ | 103 |
| Vintage Plexi Roar | Hendrix, 초기 Van Halen | Marshall Super Lead 1959 (Variac) | `drive_slope`↓ `bite`↑ | 92 |
| 80s HardRock Crunch | Slash | Marshall JCM800 2203 (Boosted) | `upmid`↑ `palm_low`↓ | 142 |
| 90s Prog Thrash Tight | Metallica, John Petrucci | Mesa/Boogie Mark IIC+ | `even_odd-10`↓ `palm_low`↓ `mid750`↓ | 82 |
| Modern Djent Surgical | Periphery | EVH 5150 III Stealth / Revv Gen | `even_odd-10`↓ `low`↓ `palm_low`↑ `upmid`↑ `palm_high`↑ `touch_chord`↑ | 145 |
| British Chime Jangle | The Edge, Brian May | Vox AC30 Top Boost | `air`↑ `even_odd-10`↓ | 44 |
| 00s Rectifier Wall | 2000년대 뉴메탈 | Mesa/Boogie Dual Rectifier | `low`↑ | 109 |
| Tweed Raw Breakup | Neil Young | Fender Tweed Deluxe (5E3) | 없음 | 20 |
| Pop Session Platform | Tim Pierce, Michael Landau | 블랙페이스·AC30·Dumble 계열을 클린~가벼운 크런치로 두고 드라이브는 페달로 | 없음 | 190 |

## 서열화 계보

| 시기 | 순위를 어떻게 냈나 | 바꾼 까닭 |
|---|---|---|
| 2026-11-27 설계서 v0.2.1 | 골든 앵커와의 96차원 거리 D(수축 마할라노비스 + EQ 보정 잔차)로 `Score = λ·Q_tech/100 + (1−λ)·exp(−γ·D)` | 초도 컨셉 |
| 2026-11-28~29 1단계 ([#1](https://github.com/hwang-yeonsu/nam-map/pull/1)) | 사용자가 고른 골든들의 평균과의 거리만으로 순위(96차원·기준선 72차원). 기술 품질은 옆에 표시만 | λ·γ는 승인되지 않은 제안이었고, 품질을 섞으면 품질 높은 범용 캡처가 위쪽을 채운다 |
| 2026-11-29 ([#18](https://github.com/hwang-yeonsu/nam-map/pull/18)) | 결함 3지표의 선으로 거르기. 기술 품질을 귀와 맞춰 보는 청취 단계 삭제 | 점수가 사실상 에일리어싱 하나로 움직였고 귀와 맞지 않았다 |
| 2026-11-30 ([#20](https://github.com/hwang-yeonsu/nam-map/pull/20), [#21](https://github.com/hwang-yeonsu/nam-map/pull/21)) | 의미 등급 → 소리 점수. 골든은 즐겨찾기로 바꾸고, 골든 거리 코드와 그 검증(숨긴 골든·대리 실측·블라인드 청취) 삭제 | 사용자가 추천을 '요구사항에 가장 가까운 순서'로 다시 정의했다 |
| 2026-12-01~02 ([#25](https://github.com/hwang-yeonsu/nam-map/pull/25), [#26](https://github.com/hwang-yeonsu/nam-map/pull/26)) | 아키타입 특징을 데이터로(Metric + 방향) | 시드 6개만 점수를 가졌다. 더한 아키타입도 점수를 갖게 했다 |
| 2026-12-02~03 ([#33](https://github.com/hwang-yeonsu/nam-map/pull/33), [#34](https://github.com/hwang-yeonsu/nam-map/pull/34), [#35](https://github.com/hwang-yeonsu/nam-map/pull/35)) | 특징 세 항목 뒤집기. 순위 표·띠·리지라인 화면 | 기준 앰프 캡처의 실측 방향이 설계서와 반대였다 |
| 2026-12-09~10 ([#55](https://github.com/hwang-yeonsu/nam-map/pull/55), [#57](https://github.com/hwang-yeonsu/nam-map/pull/57), [#58](https://github.com/hwang-yeonsu/nam-map/pull/58)) | 입력 기준이 있는 캡처는 12 dBu로 맞춰 전체 재측정. 재생도 같은 세기·−25 LUFS. 특징 재검정 | 캡처마다 앰프가 받는 세기가 달라 공정한 비교가 아니었다 |
| 2026-12-10 ([#59](https://github.com/hwang-yeonsu/nam-map/pull/59), [#61](https://github.com/hwang-yeonsu/nam-map/pull/61)) | 넘기는 NAM 블록 Output을 0 dB로 고정. 용어 정리(서명 → 아키타입 특징, 측정값 → Metric) | 프리셋 게인과 블록 사이 상호작용은 프리셋 쪽 몫이다 |

## 확인된 것과 아닌 것

- **확인:** 측정 대상 624개를 모두 추론·측정했다(실패 0, 마지막 전체 측정 3,666초). 처음 받은 428개 × 서브모델 2개를 파이썬 NAM(`neural-amp-modeler` 0.13.0)으로 48 kHz 추론했다(CPU 실시간 배율 중앙값 0.043). 결함을 심은 변형의 99.6%에서 기술 품질 점수가 원본보다 낮았다(코드가 결함에 반응한다는 것만 보인다). 순위·거르기·인계 규칙은 합성 신호로 테스트하고, CI는 ruff·mypy·pytest를 돌린다.
- **미확인:** 소리 점수가 귀에 맞는지(청취 안 함, 태그는 에이전트 판정). 파이썬 NAM 출력이 페달(NeuralAmpModelerCore)과 같은지. 페달에 모델 넣기의 실기([#50](https://github.com/hwang-yeonsu/nam-map/issues/50))와 TONE3000 NAM Loader 블록의 모델 속성 이름(추정). 캐비넷 확인 채점. 서브모델과 Lite·Full의 대응. TONE3000 실계정 로그인·검색·다운로드(목으로만 테스트). 남은 일은 [열린 이슈](https://github.com/hwang-yeonsu/nam-map/issues)에 있다.

## 설계서

[docs/nam_a2_darkglass_anagram.md](docs/nam_a2_darkglass_anagram.md)는 2026-11-27 초도 설계서 v0.2.1 원문이고, 고치지 않는다. 지금과 다른 점:

| 설계서 | 지금 |
|---|---|
| 골든 앵커와의 거리 + 기술 품질 점수로 순위 | 의미 등급 → 후보 중 위치의 평균. 거르기는 결함 3지표의 선으로만, 기술 품질 점수는 참고 표시, 골든은 즐겨찾기 |
| 자연어 → 프리셋 자동 컴파일러 | 말 해석은 Claude 스킬, 프리셋은 anagram-tone-maker. nam-map은 캡처 선택·전달·모델 넣기까지 |
| UMAP·PCA는 순위에 개입하지 않는 선택 보기로만, 투영 신뢰도(Trustworthiness·Continuity) 점수와 함께 | 화면은 Metric 하나씩 보인다. 위 UMAP 그림은 화면 밖 일회 분석이고, 투영 신뢰도는 재지 않았다 |

캐비넷 확인(Gate 0)과 96차원 특징은 설계서 그대로다.

## 실행

이 레포에는 모델·IR·측정 결과가 없다. 받은 모델과 IR, 모델별 결과는 `local/`에만 두고 커밋하지 않는다. TONE3000에서는 사용자가 터미널에서 승인한 톤만 받는다.

<details>
<summary>설치와 주요 명령</summary>

```
uv sync
uv run nam-map evaluate <프로파일 폴더>      # 재기(증분)
uv run nam-map gate0 calibrate               # 캐비넷 확인 기준
uv run nam-map qtech calibrate               # 기술 품질 기준
uv run nam-map set-reference-ir <캐비넷 IR wav>
uv run nam-map set-di <DI 클립 wav>
uv run nam-map recommend <아키타입>
uv run nam-map serve                         # http://127.0.0.1:8766/guide
```

- 데이터 루트는 `--root`(기본 `local`)다. 명령 목록은 `uv run nam-map --help`에 있다.
- 에이전트용 명령표와 규칙은 [SKILL.md](.claude/skills/nam-map/SKILL.md)에, 데이터나 코드가 바뀐 뒤 할 일은 [docs/runbook.md](docs/runbook.md)에 있다.

</details>

<details>
<summary>Anagram에 모델 넣기(WSL)</summary>

`uv run nam-map upload <profile_id>`는 `capture`가 넘기는 캡처의 TONE3000 톤을 페달의 TONE3000 자리에 넣는다. Darkglass Suite 6.10.0이 TONE3000 탭에서 톤을 보내는 순서(HID 목록 확인 → USB 시리얼 전송)를 따랐고, 페달에서는 아직 돌려 보지 않았다. 톤 전체를 보내므로(큰 톤은 20 MB가 넘는다) 첫 전송은 페달에 없는 작은 톤으로 한다. Suite로 이미 넣은 톤은 보내지 않고 경로만 받으니, 그것으로 먼저 페달 목록 읽기를 확인할 수 있다.

- 출력 `device_path`는 `/data/user-files/neural-models-t3k/<tone_id>/<model_id>.nam`이고, 프리셋의 TONE3000 NAM Loader 블록이 이 경로를 가리킨다.
- 톤 단위로 넣는다. 그 톤이 이미 있으면 보내지 않는다(`uploaded: false`). 톤은 있는데 그 모델이 없으면 거절한다 — Suite TONE3000 탭에서 그 톤을 뺀(Unsync) 뒤 다시 한다.
- 페달에 없는 톤은 TONE3000 API에서 톤 정보를 받아 함께 보낸다. `T3K_CLIENT_ID`와 `t3k login` 토큰이 필요하다. 라이브러리에서 뺀 모델은 보내지 않는다.
- 펌웨어 1.13 이상, 기기 능력 `t3k-v2`가 필요하다. 보내다 멈추면 페달을 껐다 켜고, Suite TONE3000 탭에 그 톤이 보이면 뺀 뒤 다시 한다.
- anagram-tone-maker(MCP 포함)와 동시에 쓰지 않는다 — 같은 HID 노드를 쓴다.

처음 한 번:
1. Windows: `winget install usbipd`(usbipd-win). Windows에서 직접 할 일은 이것뿐이다.
2. WSL: hidraw 권한(udev 규칙). 시리얼(`/dev/ttyACM*`)은 `dialout` 그룹이면 된다(`id`로 확인).
   ```
   echo 'KERNEL=="hidraw*", ATTRS{idVendor}=="2fa6", ATTRS{idProduct}=="2500", MODE="0660", GROUP="plugdev"' | sudo tee /etc/udev/rules.d/70-anagram.rules
   sudo udevadm control --reload-rules
   ```

넣을 때마다: 페달을 USB로 꽂고 WSL에서 `uv run nam-map upload <profile_id>`.
- WSL에 페달이 안 보이면 `upload`가 usbipd-win으로 붙인다(`usbipd attach --wsl`). 붙어 있는 동안 Windows(Suite)에서는 페달이 안 보인다. 처음 붙일 때 Windows 관리자 확인 창이 한 번 뜬다('예'를 누르면 `usbipd bind`로 공유 등록하고, 재부팅해도 남는다).
- Suite가 페달을 잡고 있으면 실패한다(`Device busy`). WSL에서 `taskkill.exe /F /IM "Darkglass Suite.exe"`로 끄고 다시 한다.
- 붙였는데 노드가 안 생기면 `sudo modprobe -a usbhid hid_generic cdc_acm`.
- Windows로 돌려줄 때: `"/mnt/c/Program Files/usbipd-win/usbipd.exe" detach --hardware-id 2fa6:2500`(페달 USB를 뺐다 꽂아도 된다).

</details>
