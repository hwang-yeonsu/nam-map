# 현대 일렉기타 시그널 체인에서의 NAM A2 및 Darkglass Anagram 톤 운용 고도화 초도 컨셉 설계서

* **문서 버전:** `v0.2.1 (Quality-First High-Dimensional Architecture)`
* **작성 기준일:** 2026-11-27
* **대상 하드웨어 및 펌웨어 기준:** Darkglass Anagram (`KosmOS 1.19.1+` / Darkglass Suite `6.11.4+`), Neural Amp Modeler Architecture 2 (`NAM A2-Full` / `A2-Lite`)
* **참조 오픈소스 규격:** `basster6/anagram-tone-maker` (MIT License, USB WebHID 프로토콜 및 블록 카탈로그)

---

## 1. 프로젝트 개요 및 핵심 설계 철학

### 1.1 추진 배경 및 목표

Neural Amp Modeler Architecture 2(이하 NAM A2)의 도입으로 신경망 앰프 캡처의 정확도는 중앙값 $\text{ESR}$ 기준 기존 $0.0062$에서 $0.0033$ 수준으로 비약적인 발전을 이루었으며, Darkglass Anagram 역시 `KosmOS 1.16`$\sim$`1.19.1` 업데이트를 통해 자체 $32\text{-bit} / 48\text{ kHz}$ 헥사코어 DSP 상에서 복수의 NAM A2 모델 구동과 TONE3000 블록 통합, 최대 $126$개 씬(Scene) 제어를 지원하게 되었다.

그러나 공개 생태계에 존재하는 수천 개의 서드파티 `.nam` 프로파일은 캡처 환경과 사후 품질이 균일하지 않으며, 사용자의 물리적 출력 환경(리얼 파워앰프 및 리얼 캐비넷)과 결합할 때 최고 품질의 프로파일을 정밀하게 선별·세팅하기 어렵다. 본 프로젝트는 **사운드 및 매칭 품질 최우선주의** 아래 다음 4가지 목표를 달성하는 통합 엔지니어링 파이프라인을 구축한다.

1. **단일 메트릭 기반 퀄리티 서열화 ($Q_{\text{tech}}$):** 원본 리앰핑 파일이 없는 블랙박스 상태의 서드파티 NAM A2 프로파일들을 표준 오프라인 측정 벤치에 통과시켜 기술적 무결성 기준으로 단일 점수화 및 서열화한다.
2. **고차원 무손실 톤 스펙트럼 매핑 및 다차원 진단 레퍼런스 맵 구축:** 인간 시야에 맞춘 2·3차원 압축 손실을 배제하고, 고해상도 다차원 특징 공간($\mathbf{z} \in \mathbb{R}^{96}$, 차원 확장 개방형) 상에서 장르별 대표 아티스트의 레퍼런스 정답과 후보 프로파일 간의 상대적 근접도를 직접 연산·매핑한다. 시각화는 매칭 품질을 저해하지 않는 선에서 왜곡 없는 고차원 네이티브 진단 뷰(서브스페이스 거리 분해, 평행 좌표계, 거리 행렬 히트맵 등)로 선택 제공한다.
3. **자연어 기반 Darkglass Anagram 프리셋 자동 컴파일:** 사용자의 자연어 톤 요구사항을 해석하여 최적의 NAM A2 프로파일 선택, 잔차 $\Delta\text{EQ}$ 정밀 보정, 이펙트 체인 및 씬 매크로 할당이 완료된 Anagram 프리셋을 자동 생성·배포한다.
4. **생태계 최신화 및 외부 프로파일 수급 검토 (Optional):** KosmOS 온보드 블록 매니페스트와 Anagram Marketplace 카탈로그를 주기적으로 동기화하여 블록 스키마의 최신성을 유지한다. 단, TONE3000의 경우 전체 자동 스윕이 불가능하므로 목표 톤 컨셉에 맞는 검색·추출을 어떻게 수행할지에 대해서는 현 단계에서 설계를 유보하고 추후 과제로 고민한다.

### 1.2 대상 물리 시그널 체인 정의

본 시스템이 전제하는 기본 물리 시그널 경로는 다음과 같다.

$$
\text{Electric Guitar} \rightarrow \text{Darkglass Anagram (Amp-Only NAM A2 + FX)} \rightarrow \text{Tube Enhancer} \rightarrow \text{Real Amp FX Return} \rightarrow \text{Real Guitar Cabinet}
$$

* **핵심 운용 전제:** 후단에 진공관 인헨서, 리얼 앰프 파워부(Return), 물리 기타 캐비넷이 실재하므로 멀티이펙터 내부에서는 순수 프리앰프/앰프 헤드 캡처(Amp-Only / Direct No-Cab)만을 운용해야 하며, 캐비넷 시뮬레이션이나 마이킹 성분이 이중으로 겹치는 현상을 원천 차단해야 한다.

### 1.3 아키텍처 핵심 원칙

1. **고차원 연산 우선 및 저차원 투영 병목 배제 (Quality over Low-D Projection):** UMAP이나 PCA 같은 2·3차원 축소 기법은 위상 왜곡(Crowding/Tearing)과 미세 배음·다이내믹 정보 손실을 필연적으로 수반한다. 따라서 본 설계에서는 특징 추출부터 근접도 산출, 프로파일 선정에 이르는 **모든 핵심 연산을 차원 축소 없는 고차원 원공간($\mathbb{R}^D, D \ge 96$)에서 $100\%$ 직접 수행**하며, 시각화 가능 여부를 이유로 특징 차원을 제한하지 않는다.
2. **하드웨어 불변 코어와 지연 보정의 분리:** 기타 본체, 픽업 종류, 진공관 인헨서, 리얼 캐비넷 등의 물리적 기변 가능성이 전체 톤 데이터베이스의 재구축을 유발하지 않도록 **하드웨어 불변 정규화 도메인(Canonical Dry-DI Domain)** 위에서 상대적 정답 근접도를 먼저 계산한다. 픽업이나 리얼 캐비넷 특성은 사용자의 명시적 요청이 있을 때만 프리셋 컴파일러의 최전단과 최후단에 보정 연산자 $\Delta\mathbf{z}_{\text{rig}}$로 지연 반영한다.

---

## 2. 전체 시스템 아키텍처 (4-Layer Pipeline)

전체 시스템은 오프라인 고차원 정밀 분석 백엔드(Python)와 프리셋 컴파일·하드웨어 제어 모듈(TypeScript / WebHID), 그리고 선택적 블록 최신화 계층으로 구성된 4계층 파이프라인으로 동작한다.

```
+-----------------------------------------------------------------------------------+
| [Layer 4] Block Ecosystem Sync & Profile Sourcing (Optional)                      |
|  - KosmOS Firmware Block Manifest Dumper (via WebHID) & Marketplace Indexer       |
|  - TONE3000: Concept-Based Search / Extraction Strategy (TBD - Future Discussion) |
+-----------------------------------------+-----------------------------------------+
                                          | Local .nam Pool & Updated Block Schemas
                                          v
+-----------------------------------------------------------------------------------+
| [Layer 1] Offline Quality Bench & Gatekeeper (48 kHz / 32-bit Headless Runner)    |
|  - Gate 0: Cab-Leakage / Full-Rig Purity Classifier (Reject baked-in IRs)         |
|  - Metrics: Aliasing (ASR), Spectral Ringing, Dynamic Monotonicity, Meta ESR      |
|  - Output: Single Technical Quality Score Q_tech in [0, 100]                      |
+-----------------------------------------+-----------------------------------------+
                                          | Verified Amp-Only NAM A2 Pool
                                          v
+-----------------------------------------------------------------------------------+
| [Layer 2] High-Dimensional Native Tone Manifold (R^96+, Zero Projection Loss)     |
|  - Dual-Anchor Alignment (Circuit Golden Captures + Standard Projection Operator) |
|  - Orthogonal Decomposition: Nonlinear Feel (R^64) (+) Linear ERB Voicing (R^32)  |
|  - Metric: Shrinkage Block-Mahalanobis + Post-Delta_EQ Irreducible Nonlinear Dist |
|  - Optional Inspection: N-D Parallel Coords, Subspace Breakdown, Distance Matrix  |
+-----------------------------------------+-----------------------------------------+
                                          | Ranked Profile m* + 32-Band Residual
                                          v
+-----------------------------------------------------------------------------------+
| [Layer 3] Natural Language Preset Compiler for Darkglass Anagram                  |
|  - LLM Intent Parser -> Archetype, Subspace Bias, FX Chain, Scene Macros          |
|  - Constraints: Cab-Block Hard Bypass, Exact Post-NAM Delta_EQ Fit, Level Norm    |
|  - Optional On-Demand Rig Override (Pickup / Enhancer / Real Cab Compensation)    |
|  - Serializer & Deployer: basster6/anagram-tone-maker JSON + USB WebHID / MIDI    |
+-----------------------------------------------------------------------------------+
```

---

## 3. 단일 메트릭 기반 NAM A2 퀄리티 서열화 설계 ($Q_{\text{tech}}$)

### 3.1 서드파티 NAM 프로파일 평가의 기술적 난제

`.nam` 파일 내부 메타데이터에 기록된 검증 오차($\text{ESR}$, Error-to-Signal Ratio)만으로는 이종 프로파일 간 품질 서열화가 불가능하다.

1. 캡처 제작자마다 투입한 학습 신호의 게인 스테이징과 다이내믹 레인지가 다르며, 사용자 로컬 환경에는 원본 실기 앰프의 리앰핑 응답 $y_{\text{ref}}[n]$이 존재하지 않아 사후 $\text{ESR}$ 재계산이 불가하다.
2. 수치상 낮은 $\text{ESR}$을 기록한 하이게인 모델이라도 신경망 비선형 활성화 과정에서 발생하는 나이퀴스트 주파수 반사(Aliasing), $8\sim 12\text{ kHz}$ 대역의 금속성 스펙트럴 링잉(Spectral Ringing), 노트 감쇠 구간의 게이트 스퍼터링(Sputtering) 결함을 내포할 수 있다.

따라서 사전 필터링 게이트(Gate 0)와 **4대 블랙박스 계측 지표의 가중 기하평균**으로 구성된 레퍼런스 프리(Reference-Free) 평가 함수를 구축한다.

### 3.2 표준 오프라인 측정 환경 규격

* **오디오 엔진 사양:** Darkglass Anagram 하드웨어 DSP와 동일한 샘플 레이트 $f_s = 48\text{ kHz}$, 비트 심도 $32\text{-bit Float}$, 블록 버퍼 크기 $64\text{ samples}$ 고정(`KosmOS 1.19.1` 기준 수정 완료된 표준 NAM A2 입력 레벨 스케일 준수).
* **출력 라우드니스 정규화:** 각 프로파일의 마스터 볼륨 노브 캡처 위치 편차를 제거하기 위해, 표준 레퍼런스 DI 통과 파형을 통합 라우드니스 $-18\text{ LUFS}$로 정규화한 후 스펙트럼 및 엔벨로프 지표를 계측한다.
* **표준 합성 및 실연 테스트 신호 세트 (Test Stimulus Suite):**
  1. `S1 (Prime-Length Sine Bank)`: 창함수 누설(Spectral Leakage) 없이 순수 에일리어싱 성분을 분리하기 위한 소수(Prime) 샘플 주기 정현파 세트 ($f_0 \in \{443\text{ Hz}, 1249\text{ Hz}, 2633\text{ Hz}\}$).
  2. `S2 (Band-Limited Noise Burst & Silence)`: 무입력($-\infty\text{ dBFS}$, $2\text{ s}$) + 대역 제한 백색소음 버스트($20\text{ Hz}\sim 18\text{ kHz}$) + 급격한 컷오프 꼬리 응답 구간.
  3. `S3 (Stepped Velocity Ramp DI)`: $-42\text{ dBFS}$에서 $0\text{ dBFS}$까지 $3\text{ dB}$ 간격으로 증가하는 클린 기타 코드/단음/팜뮤트 리프 및 $6\text{ s}$ 자연 서스테인 페이드아웃 신호.

### 3.3 Gate 0: Amp-Only 순수성 판별기 (Cab-Leakage Classifier)

사용자의 시그널 체인에는 리얼 캐비넷이 물리적으로 연결되어 있으므로, 메타데이터 태그가 잘못 기재되어 캐비넷 IR이나 파워앰프 마이킹 성분이 포함된(Cab-baked) 프로파일을 $100\%$ 걸러내야 한다.

`S2` 백색소음 통과 스펙트럼 $Y(f)$에 대해 다음 두 조건 중 하나라도 해당하면 지시함수 $\mathbb{I}_{\text{AmpOnly}}(m) = 0$을 부여하여 즉시 서열에서 탈락시킨다.

1. **초고역 롤오프 기울기 판정:** $5.5\text{ kHz}\sim 14\text{ kHz}$ 구간의 선형 회귀 감쇠 기울기가 $-18\text{ dB/oct}$보다 가파른 경우(전형적인 기타 스피커 콘의 저역통과 특성).
2. **켑스트럼 빗살 필터링 판정:** 로그 전력 스펙트럼의 역푸리에 변환(Real Cepstrum)에서 $0.4\text{ ms}\sim 4.0\text{ ms}$ 퀘프렌시(Quefrency) 구간에 마이크·스피커 위상 간섭 특유의 주기적 피크가 임계치 $\theta_{\text{cep}}$을 초과하는 경우.

### 3.4 4대 세부 계측 지표 및 통합 함수 $Q_{\text{tech}}$

| 기호 | 측정 항목 | 산출 수식 및 계측 원리 | 검출 대상 이상 현상 |
| :--- | :--- | :--- | :--- |
| $\text{ASR}$ | **에일리어싱 억제율** | `S1` 통과 후 정수배 배음 빈($k \cdot f_0 < f_s/2$) 에너지 합 $E_H$ 대비 비배음 폴드백 빈 에너지 합 $E_A$의 비율: $\text{ASR} = 10\log_{10}(E_A / E_H)\text{ [dB]}$ | 하이게인 피킹 시 고역에서 발생하는 디지털 거슬림 및 비음악적 배음 혼변조 |
| $R_{\text{ring}}$ | **스펙트럴 링잉 및 정숙도** | `S2` 통과 시 $8\sim 12\text{ kHz}$ 대역의 국소 스펙트럼 첨도(Kurtosis) 이상치와 무입력 구간 RMS 노이즈 플로어($L_{\text{noise}}$) 및 DC 오프셋 합산 페널티 | 과적합된 신경망 가중치로 인한 금속성 휘슬/링잉 및 대기 상태 자가 발진 |
| $D_{\text{dyn}}$ | **다이내믹 단조성 및 감쇠 연속성** | `S3` 입력 레벨 $L_{\text{in}}$ 증가에 따른 출력 RMS 미분값($\Delta L_{\text{out}} / \Delta L_{\text{in}} \ge 0$) 위반율 및 서스테인 꼬리 구간의 포락선 불연속(Zero-crossing dropout) 에너지 측정 | 볼륨 노브 클린업 시 소리가 뚝 끊기거나 부자연스럽게 찌그러지는 게이트 아티팩트 |
| $E_{\text{meta}}$ | **아키텍처·ESR 베이지안 사전점수** | `.nam` 파일 내 `validation_esr` 값에 표본 신뢰도 축소(Shrinkage)를 적용한 $-\log_{10}(\text{ESR}_{\text{adj}})$ 점수 + 아키텍처 가중치(`A2-Full`: $1.0$, `A2-Lite`: $0.92$, `A1`: $0.80$) | 원천 리앰핑 캡처 시점의 위상 정렬 불량 및 학습 미수렴 모델 필터링 |

각 원시 측정치 $x_{m,k}$를 우수할수록 $1$에 수렴하는 로지스틱 시그모이드 정규화 함수 $\sigma_k(x_{m,k}) = \left(1 + \exp\left(s_k (x_{m,k} - \tau_k)\right)\right)^{-1} \in (0, 1)$로 매핑한 뒤, 다음과 같이 단일 기술 퀄리티 점수 $Q_{\text{tech}}(m) \in [0, 100]$을 산출한다.

$$
Q_{\text{tech}}(m) = 100 \cdot \mathbb{I}_{\text{AmpOnly}}(m) \cdot \prod_{k=1}^{4} \left( \sigma_k(x_{m,k}) \right)^{w_k}, \quad \sum_{k=1}^{4} w_k = 1
$$

* **권장 가중치 벡터:** $\mathbf{w} = [w_{\text{ASR}}, w_{\text{ring}}, w_{\text{dyn}}, w_{\text{meta}}]^\top = [0.35, 0.25, 0.25, 0.15]^\top$.
* **설계 의도:** 가중 기하평균 구조를 취함으로써, 메타데이터 $\text{ESR}$이 아무리 낮더라도 에일리어싱($\text{ASR}$)이나 고역 링잉 중 단 하나의 치명적 결함($\sigma_k \rightarrow 0$)만 발견되어도 전체 점수가 급격히 깎여 상위 랭킹 진입이 차단된다.

---

## 4. 고차원 무손실 톤 스펙트럼 및 아티스트 레퍼런스 매핑 설계

### 4.1 도메인 정합: 이중 기준점 정규화 (Dual-Anchor Canonicalization)

장르별 대표 아티스트의 레퍼런스 사운드(앨범 스템)에는 캐비넷과 마이킹 특성이 포함되어 있는 반면, 평가할 NAM 프로파일들은 Amp-Only 상태라는 도메인 불일치 문제를 해결하기 위해 **이중 기준점 정규화**를 도입한다.

1. **1차 골든 앵커 (회로 기반 Amp-Only 원점):** 대표 아티스트의 시그니처 사운드를 형성한 실기 앰프 회로와 표준 노브 세팅의 최상위 검증 Amp-Only 캡처(및 SPICE 물리 회로 기준 응답)를 각 아키타입 군집의 1차 중심점($\boldsymbol{\mu}_r \in \mathbb{R}^D$)으로 삼는다.
2. **2차 스템 투영 연산자 ($H_{\text{proj}}(\omega)$):** 실제 마스터 레코딩에서 분리한 기타 스템(Isolated Guitar Stem)과 스펙트럼 윤곽을 직접 대조하여 중심점을 정밀 보정할 때만, 모든 후보 Amp-Only 프로파일 출력에 단일 평탄화 측정용 기준 임펄스 응답 $H_{\text{proj}}(\omega)$를 수학적 투영 연산자로 동일하게 합성하여 비교한다. 모든 후보에 동일한 선형 시불변 연산자가 곱해지므로 캐비넷 변수는 상쇄되고 순수 앰프 전달함수 간 상대적 위상이 보존된다.

### 4.2 직교 분해된 고해상도 96차원 음향 특징 공간 ($\mathbf{z} \in \mathbb{R}^{96}$)

시각화 편의를 위해 앰프 특성을 소수의 스칼라 지표나 2·3개 축으로 조기 압축하면, 좁은 대역의 인덕터 EQ 노치(예: Mesa Mark 계열 $750\text{ Hz}$ 딥)나 **입력 레벨에 따라 교차하는 고차 배음의 비선형 궤적**이 평균화되어 소실된다.

더 나아가 실전 멀티이펙터 운용 관점에서는 **후단 EQ 블록으로 완벽히 보정 가능한 선형 주파수 응답 차이**와 **어떤 EQ로도 고칠 수 없는 앰프 고유의 비선형 질감·반응성 차이**를 수학적으로 분리해야 최고 품질의 매칭이 가능하다. 이를 위해 전체 톤 공간 $\mathcal{M} \subset \mathbb{R}^{96}$(필요시 해상도를 $\mathbb{R}^{128+}$ 이상으로 확장 가능한 개방형 텐서 구조)을 비선형 고유 부분공간($\mathcal{S}_{\text{nonlin}} \in \mathbb{R}^{64}$)과 선형 보이싱 부분공간($\mathcal{S}_{\text{lin}} \in \mathbb{R}^{32}$)의 직교합으로 설계한다.

$$
\mathbf{z} = \mathbf{z}_{\text{nonlin}} \oplus \mathbf{z}_{\text{lin}} \in \mathbb{R}^{64} \oplus \mathbb{R}^{32} = \mathbb{R}^{96}
$$

| 부분공간 분류 | 차원 수 | 세부 구성 및 물리·심리음향적 계측 정의 | 후단 $\Delta\text{EQ}$ 보정 가능 여부 |
| :--- | :--- | :--- | :--- |
| **1. 레벨별 배음 행렬 ($\mathcal{S}_{\text{harm}}$)** | $36\text{D}$ | $4$개 입력 드라이브 구간($-30, -20, -10, -3\text{ dBFS}$) $\times$ $9$개 배음 차수($H_2 \sim H_{10}$) 에너지 분포 행렬. 클린에서 풀 새츄레이션까지 짝수차/홀수차 배음이 교차·성장하는 비선형 궤적 전체를 무손실 포착 | **불가** (앰프 고유 비선형성) |
| **2. 대역별 다이내믹·새그 ($\mathcal{S}_{\text{dyn}}$)** | $16\text{D}$ | $4$개 주요 주파수 대역별 어택 초기 $15\text{ ms}$ 파고율 변화($\Delta\text{Crest}$), 팜뮤트 시 초저역($60\sim 140\text{ Hz}$) 댐핑 시정수, 코드 타격 후 파워앰프 전압 새그 복원 시정수($\tau_{\text{sag}}$) 및 압축 곡률 | **불가** (시간축 포락선 비선형성) |
| **3. 연속 터치 반응성 ($\mathcal{S}_{\text{touch}}$)** | $12\text{D}$ | 피킹 벨로시티($L_{\text{in}}$) 연속 변화에 따른 $\text{THD}$ 미분 기울기 곡선, 스펙트럴 무게중심 이동률($\partial f_c / \partial L_{\text{in}}$), 클린-브레이크업 전이 임계점 및 볼륨 노브 클린업 선형성 | **불가** (연주자 손맛·반응성 결정) |
| **4. ERB 심리음향 보이싱 ($\mathcal{S}_{\text{lin}}$)** | $32\text{D}$ | 인간 청각 임계대역에 맞춘 $50\text{ Hz}\sim 12\text{ kHz}$ 구간의 $32$-Band ERB(Equivalent Rectangular Bandwidth) 평균 전달함수 곡선. 좁은 대역의 미드 스쿱이나 어퍼미드 피크까지 고해상도로 보존 | **보정 가능** (Anagram Post-EQ 피팅 대상) |

### 4.3 장르별 대표 아티스트 초기 레퍼런스 아키타입 구성안

| 아키타입 ID | 대표 아티스트 / 사운드 지향점 | 기준 회로 앵커 (Amp-Only) | 고차원 부분공간 핵심 서명 ($\mathcal{S}_{\text{harm}}, \mathcal{S}_{\text{dyn}}, \mathcal{S}_{\text{touch}}, \mathcal{S}_{\text{lin}}$) |
| :--- | :--- | :--- | :--- |
| `Clean_Glassy_Funk` | Cory Wong / Nile Rodgers / Mayer Clean | Fender Twin / Blackface Deluxe | 전 구간 극저 왜율($\mathcal{S}_{\text{harm}}$), 무압축에 가까운 빠른 어택 보존($\mathcal{S}_{\text{dyn}}$), $300\sim 600\text{ Hz}$ 완만한 딥과 투명한 초고역($\mathcal{S}_{\text{lin}}$) |
| `Blues_EoB_Vocal` | John Mayer (Continuum/Trio) / Robben Ford | Dumble ODS / Two-Rock Custom | $-20\sim -10\text{ dBFS}$ 구간에서 $H_2, H_4$ 짝수차 배음 우세 성장($\mathcal{S}_{\text{harm}}$), 최상위 벨로시티 미분 기울기($\mathcal{S}_{\text{touch}}$), $700\text{ Hz}\sim 1.2\text{ kHz}$ 보컬 미드 밀도($\mathcal{S}_{\text{lin}}$) |
| `Vintage_Plexi_Roar` | Jimi Hendrix / Eddie Van Halen (Early) | Marshall Super Lead 1959 (Variac) | 고입력 시 탄력적인 파워앰프 새그 시정수 $\tau_{\text{sag}}$($\mathcal{S}_{\text{dyn}}$), 풍부한 고차 배음 확산과 유기적 클린업($\mathcal{S}_{\text{touch}}$), $2.5\sim 4\text{ kHz}$ 강한 바이트($\mathcal{S}_{\text{lin}}$) |
| `80s_HardRock_Crunch` | Slash / Classic Heavy Metal | Marshall JCM800 2203 (Boosted) | 중·고입력 비대칭-대칭 혼합 클리핑 궤적($\mathcal{S}_{\text{harm}}$), 단단한 중저역 댐핑($\mathcal{S}_{\text{dyn}}$), 어퍼미드 중심의 공격적 스펙트럼($\mathcal{S}_{\text{lin}}$) |
| `90s_Prog_Thrash_Tight` | Metallica (MOP/AJFA) / John Petrucci | Mesa/Boogie Mark IIC+ (Lead GEQ) | 치밀한 홀수차 배음($H_3, H_5, H_7$) 정렬($\mathcal{S}_{\text{harm}}$), 초단 로우컷 기반 빠른 팜뮤트 감쇠($\mathcal{S}_{\text{dyn}}$), $750\text{ Hz}$ 정밀 인덕터 V-스쿱($\mathcal{S}_{\text{lin}}$) |
| `Modern_Djent_Surgical` | Periphery (Misha Mansoor) / Modern Metalcore | EVH 5150 III Stealth / Revv Gen | 고밀도 홀수차 포화($\mathcal{S}_{\text{harm}}$), 최소 새그 및 극단적 $60\sim 120\text{ Hz}$ 타이트니스($\mathcal{S}_{\text{dyn}}$), $1.5\sim 3.5\text{ kHz}$ 메탈릭 어택 피크($\mathcal{S}_{\text{lin}}$) |

### 4.4 EQ 보정 잔차를 반영한 고차원 정밀 매핑 함수

고차원 공간($D=96$)에서 소수 골든 샘플로 표본 공분산 행렬을 추정할 때 발생하는 특이성(Singularity) 문제를 방지하기 위해 Ledoit-Wolf 수축 추정(Shrinkage Estimation)이 적용된 블록 정밀도 행렬 $\mathbf{\Omega}_r = \left((1-\beta)\mathbf{\Sigma}_r + \beta \mathbf{I}\right)^{-1}$을 사용한다.

특히 본 시스템은 단순 원시 거리만 재는 것이 아니라, **Anagram의 후단 Parametric EQ 블록($\boldsymbol{\theta}_{\text{EQ}} \in \Theta$, 최대 $\pm 4.5\text{ dB}$ 제약)이 선형 보이싱 오차를 보정한 뒤에도 끝내 남는 비선형·잔차 거리**를 계산하여 프로파일을 선발한다.

1. **보정 불가능 비선형 거리 ($d_{\text{nonlin}}$):** 배음 행렬, 새그/타이트함, 터치 반응성이 일치하는 정도를 $64$차원 부분공간에서 직접 계측한다.

$$
d_{\text{nonlin}}(m, r) = \sqrt{(\mathbf{z}_{\text{nonlin}, m} - \boldsymbol{\mu}_{\text{nonlin}, r})^\top \mathbf{\Omega}_{\text{nonlin}, r} (\mathbf{z}_{\text{nonlin}, m} - \boldsymbol{\mu}_{\text{nonlin}, r})}
$$

2. **$\Delta\text{EQ}$ 보정 후 잔류 선형 거리 ($d_{\text{post-EQ}}$):** $32$-Band ERB 공간에서 Anagram 내장 4밴드 파라메트릭 EQ 전달함수 $\mathbf{h}_{\text{EQ}}(\boldsymbol{\theta}_{\text{EQ}})$로 최적 피팅했을 때 남는 잔차 거리와 보정 전 원시 선형 거리($d_{\text{pre-EQ}}$)를 산출한다.

$$
d_{\text{post-EQ}}(m, r) = \min_{\boldsymbol{\theta}_{\text{EQ}} \in \Theta} \left\| \mathbf{z}_{\text{lin}, m} + \mathbf{h}_{\text{EQ}}(\boldsymbol{\theta}_{\text{EQ}}) - \boldsymbol{\mu}_{\text{lin}, r} \right\|_{\mathbf{\Omega}_{\text{lin}, r}}
$$

3. **통합 고차원 톤 거리 ($D_{\text{tone}}$) 및 최종 매칭 스코어:**

$$
D_{\text{tone}}(m, r) = \sqrt{ \alpha_{\text{nl}} \cdot d_{\text{nonlin}}^2(m, r) + \alpha_{\text{res}} \cdot d_{\text{post-EQ}}^2(m, r) + \alpha_{\text{raw}} \cdot d_{\text{pre-EQ}}^2(m, r) }
$$

$$
\text{Score}(m \mid r) = \lambda \cdot \left(\frac{Q_{\text{tech}}(m)}{100}\right) + (1 - \lambda) \cdot \exp\left(-\gamma \cdot D_{\text{tone}}(m, r)\right), \quad \lambda \in [0, 1]
$$

여기서 가중치를 $\alpha_{\text{nl}} = 0.65, \alpha_{\text{res}} = 0.25, \alpha_{\text{raw}} = 0.10$으로 설정하면, **평균 EQ는 약간 다르더라도 진공관 배음 궤적과 피킹 반응성($d_{\text{nonlin}}$)이 레퍼런스와 완벽히 일치하여 후단 $\Delta\text{EQ}$ 적용 시 정답에 가장 근접하는 최고 품질의 프로파일**을 정확히 찾아낸다(기술 퀄리티 비중 권장값 $\lambda = 0.35$).

### 4.5 무손실 다차원 진단 및 선택적 시각화 전략 (Dimension-Agnostic Inspection)

시각화는 연산 파이프라인과 완전히 분리된 읽기 전용 진단 계층(Read-Only Diagnostic View)으로만 작동하며, 억지로 2·3차원 산점도에 우겨넣지 않고 고차원 데이터를 왜곡 없이 드러내는 다음 기법들을 우선 채택한다.

1. **부분공간별 오차 분해 바 & EQ 보정 전후 비교 뷰 (Subspace Distance Breakdown):** 상위 후보 프로파일들에 대해 $d_{\text{nonlin}}$(배음·다이내믹·터치 각 항목별 오차)과 $d_{\text{pre-EQ}} \rightarrow d_{\text{post-EQ}}$ 감소 폭을 정량 수치 및 분해 막대로 제시한다. 왜 특정 프로파일이 1위로 선정되었는지 차원 손실 없이 즉각 검증할 수 있다.
2. **다축 평행 좌표계 (N-Dimensional Parallel Coordinates) 및 배음 성장 곡선:** $2\sim 3$차원의 한계를 넘어 $10\sim 20$개 이상의 핵심 고차원 슬라이스 축을 나란히 배치하여 목표 아티스트 레퍼런스의 허용 밴드(Confidence Ribbon) 안에 후보 프로파일의 궤적이 정확히 들어오는지 확인한다.
3. **고차원 정밀 거리 행렬 히트맵 & 계층적 덴드로그램 ($N \times R$ Distance Matrix):** 투영 왜곡이 전혀 없는 순수 $96$차원 거리 행렬 $D_{\text{tone}}(m, r)$ 자체를 히트맵과 계층 군집 트리(Dendrogram)로 표현하여 전체 보유 프로파일과 아티스트 레퍼런스 간의 정확한 위상 관계를 파악한다.
4. **보조용 2D/3D 거시 요약 뷰 (Optional, Non-Binding):** 전체 라이브러리 분포를 직관적으로 훑어보고 싶을 때만 선택적으로 UMAP/PCA 뷰를 렌더링하되, 투영 신뢰도 지표(`Trustworthiness` 및 `Continuity` 점수)를 함께 표기하고 실제 매칭 순위 산정에는 일절 개입시키지 않는다.

---

## 5. 자연어 기반 Darkglass Anagram 프리셋 자동 컴파일러

### 5.1 하드웨어 및 프로토콜 기반 (`KosmOS 1.19.1` 기준)

프리셋 컴파일러는 오픈소스 `basster6/anagram-tone-maker`의 블록 카탈로그와 USB WebHID 제어 규격을 기반으로 최신 `KosmOS 1.19.1` 펌웨어 사양을 완벽히 활용하도록 설계한다.

* **신경망 로더 확장성:** `KosmOS 1.18.1` 이후 프리셋당 3개 로더 제한이 해제되어 최대 $5$개의 `NAM A2-Full` 또는 $9$개의 `NAM A2-Lite` 블록을 단일 프리셋 내 채널 스위칭용으로 동시 적재할 수 있으며, `Tone3000` 전용 블록의 내장 Blend 및 EQ 포지션 파라미터를 제어할 수 있다.
* **레벨 정합성 확보:** `KosmOS 1.19.1`에서 패치된 NAM A2 입력 레벨 회귀 버그(Input-level regression fix) 기준에 맞춰 컴파일러의 디지털 게인 스테이징 상수를 고정한다.
* **씬 및 매크로 제어:** 프리셋당 최대 $126$개 씬(`Control Active` / `Control All` 모드 지원)과 상단 로터리 노브·풋스위치·익스프레션 바인딩(다중 타겟 매크로 및 `max < min` 역방향 스윕 포함)을 JSON으로 직렬화한다.

### 5.2 물리 시그널 체인 맞춤형 3대 강제 제약 조건 (Hard Constraints)

`Anagram` $\rightarrow$ `Tube Enhancer` $\rightarrow$ `Real Amp Return` $\rightarrow$ `Real Cab` 체인을 보호하기 위해 컴파일러 솔버에 다음 규칙을 하드코딩한다.

1. **Cab / IR 블록 원천 차단 규칙:** 메인 앰프 리턴으로 연결되는 `1/4" Output (Out 3/4)` 직렬 경로에는 내장 Cab 블록 및 IR Loader 블록 배치를 금지한다. 단, 사용자가 자연어로 *"공연장 PA 콘솔 동시 송출(FOH Direct)"*을 요청한 경우에 한해 NAM 블록 직후에 병렬 Split 노드를 생성하여 `XLR Out (Out 1/2)` 분기에만 Cab 블록을 삽입한다.
2. **고해상도 ERB 잔차 기반 $\Delta\text{EQ}$ 직결 합성:** 4.4절의 $32$-Band ERB 공간 최적화 과정에서 이미 도출된 최적 파라미터 해 $\boldsymbol{\theta}_{\text{EQ}}^*$를 그대로 가져와, NAM 블록 직후에 배치되는 Anagram 내장 **`Parametric EQ`** 블록(및 필요시 `Hi-Pass + Lo-Pass Filter` 블록)의 중심주파수($f_c$), 게인($G \in [-4.5, +4.5]\text{ dB}$), 대역폭($Q$) 값으로 즉시 매핑한다.
3. **진공관 인헨서 입력 헤드룸 정규화:** 프로파일 간 캡처 출력 편차로 인해 후단 진공관 인헨서가 의도치 않게 클리핑되거나 볼륨 점프가 발생하지 않도록, 1단계에서 계측한 프로파일별 라우드니스 오프셋을 역산해 NAM 로더 블록의 Output Level을 항상 기준 출력 레벨로 자동 보정한다.

### 5.3 자연어 $\rightarrow$ 프리셋 컴파일 워크플로우 및 중간 표현(IR) 스키마

1. **Step 1 (LLM Intent Parsing):** 사용자의 자연어 프롬프트에서 목표 아키타입, 고차원 부분공간별 목표 오프셋(예: $\mathcal{S}_{\text{harm}}$ 게인 포화도 가감, $\mathcal{S}_{\text{dyn}}$ 타이트니스 강화 등), 전·후단 이펙트 요구사항, 씬 구성을 구조화된 중간 표현(Compiler IR JSON)으로 추출한다.
2. **Step 2 (High-D Retrieval & DSP Budgeting):** $96$차원 공간에서 $\text{Score}(m \mid r)$ 최상위 프로파일 $m^*$와 최적 $\boldsymbol{\theta}_{\text{EQ}}^*$를 동시에 조회하고 전체 블록의 헥사코어 DSP 예상 점유율을 계산한다. 멀티 앰프 씬 구성이나 고부하 스테레오 공간계 병렬 체인으로 인해 DSP 한계에 근접하면 동일 아키타입 내 고득점 `A2-Lite` 프로파일로의 전환 옵션을 제안한다.
3. **Step 3 (Chain Synthesis & Parameter Fitting):** 표준 일렉기타 시그널 순서(`Nembrini Audio Noise Gate` $\rightarrow$ `Compressor` $\rightarrow$ `Pre-Drive` $\rightarrow$ `NAM A2 Loader` $\rightarrow$ `Post Parametric EQ (Delta_EQ)` $\rightarrow$ `Modulation` $\rightarrow$ `Delay` $\rightarrow$ `Spring/Hall Reverb`)에 맞춰 블록을 배치하고 씬별 파라미터 델타값을 바인딩한다.
4. **Step 4 (JSON Export & WebHID Live Audition):** `basster6/anagram-tone-maker` 규격의 프리셋 JSON을 생성하고, 브라우저(Chrome/Edge WebHID) 또는 로컬 데몬을 통해 페달에 실시간 전송하여 슬롯 저장 전 즉시 청음(Live Audition)한다(USB 독점 충돌 방지를 위해 전송 전 Darkglass Suite 종료 상태 자동 점검).

```json
{
  "compiler_intent_ir": {
    "prompt": "존 메이어 스타일의 쫀득한 블루스 크런치 톤 만들어줘. 씬 1은 리듬, 씬 2는 솔로 부스트에 스프링 리버브랑 테이프 딜레이 살짝 걸어줘.",
    "target_archetype": "Blues_EoB_Vocal",
    "subspace_nudge": {
      "S_harm_drive_zone_2": 0.15,
      "S_lin_erb_800hz": 0.10
    },
    "rig_override": null,
    "routing_mode": "AMP_RETURN_NO_CAB"
  },
  "compiled_anagram_plan": {
    "selected_nam": {
      "filename": "T3K_ODS_CleanBreak_A2F.nam",
      "architecture": "NAM_A2_FULL",
      "q_tech": 96.2,
      "d_nonlin": 0.18,
      "d_post_eq": 0.09,
      "level_trim_db": -1.8
    },
    "main_row_blocks": [
      { "slot": 1, "block_id": "nembrini_noise_gate", "params": { "threshold_db": -62.0 } },
      { "slot": 2, "block_id": "arc_dreamer_od", "params": { "drive": 0.22, "tone": 0.54, "level": 0.68 } },
      { "slot": 3, "block_id": "neural_loader_nam", "asset": "T3K_ODS_CleanBreak_A2F.nam", "params": { "input_db": 0.0, "output_db": -1.8 } },
      { "slot": 4, "block_id": "parametric_eq_delta", "params": { "b1_freq": 140, "b1_gain": -1.2, "b2_freq": 820, "b2_gain": 1.6, "b2_q": 1.4, "b3_freq": 3400, "b3_gain": -0.9 } },
      { "slot": 5, "block_id": "tape_delay", "bypass": true, "params": { "time_ms": 380, "feedback": 0.24, "mix": 0.18 } },
      { "slot": 6, "block_id": "spring_reverb", "params": { "decay": 0.35, "mix": 0.20 } }
    ],
    "scenes": [
      { "scene_num": 1, "name": "EoB Rhythm", "overrides": { "slot_2.bypass": true, "slot_5.bypass": true } },
      { "scene_num": 2, "name": "Lead Boost", "overrides": { "slot_2.bypass": false, "slot_4.output_db": 2.5, "slot_5.bypass": false, "slot_6.mix": 0.28 } }
    ]
  }
}
```

### 5.4 지연 반영형 하드웨어 보정 레이어 (On-Demand Rig Compensation)

사용자가 기타/픽업 교체나 진공관 인헨서·캐비넷 변경을 명시적으로 알릴 때만 작동하는 격리 보정 모듈이다. 코어 고차원 레퍼런스 DB($\mathbf{z} \in \mathbb{R}^{96}$)는 일절 수정하지 않는다.

* **전단 입력 보정 (`Input Gain` / `Tilt EQ`):** 예컨대 *"오늘 고출력 세라믹 험버커 기타에서 저출력 빈티지 싱글코일 스트랫으로 바꿨어"*라고 입력하면, NAM 블록의 비선형 배음 행렬($\mathcal{S}_{\text{harm}}$) 작동 구간을 원래 의도한 드라이브 존에 맞추기 위해 전단 입력 게인을 $+3.5\text{ dB}$ 보상하고 공진주파수 차이를 다듬는 프리컨디셔닝 필터를 자동 삽입한다.
* **후단 출력 보정 (`Post Shelf / Filter`):** 예컨대 *"오늘 물린 리얼 캐비넷이 $4 \times 12$ 다크한 성향이라 먹먹해"*라고 입력하면, 체인 최후단 출력단에 로우컷($90\text{ Hz}$) 및 하이쉘프 부스트($+2.0\text{ dB}$ above $3.5\text{ kHz}$) 오프셋 $\Delta\mathbf{z}_{\text{rig}}$를 추가한다.

---

## 6. 외부 생태계 최신화 및 프로파일 수급 검토 과제 (Optional)

로컬 블록 스키마의 진부화를 막기 위한 최신화 방안과 외부 NAM 프로파일 수급에 관한 검토 방향은 다음과 같다.

1. **TONE3000 프로파일 수급 방향 (추후 고민 및 검토 필요):**
   * 방대한 유저 업로드 규모와 플랫폼 운영 정책상 TONE3000 전체를 대상으로 한 자동 스윕은 불가능하다.
   * 따라서 전수 수집이 아니라 **목표하는 톤 컨셉이나 아키타입에 부합하는 후보만 선별적으로 검색·추출**하는 접근이 필요하며, 이를 구체적으로 어떤 기준과 방식으로 풀어낼지는 코어 측정·매칭 파이프라인(Layer 1$\sim$3) 구축 이후 추후 고민할 과제로 남겨둔다(현 단계에서는 설계 제외).
2. **Darkglass KosmOS 온보드 블록 매니페스트 동기화:**
   * 신규 KosmOS 펌웨어 업데이트 후 Anagram을 USB로 연결하면 WebHID 디바이스 디스크립터 및 블록 열거 패킷을 스캔하여 새로 추가된 내장 블록(예: `Hi-Five 103`, `Pheral 91 Phaser`, `Axioma` 등)이나 변경된 파라미터 스케일을 감지하고 로컬 `block_catalog.json`의 버전 Diff를 자동 갱신한다.
3. **Anagram Marketplace 인덱싱 및 폴백(Fallback) 매핑:**
   * 마켓플레이스에 등록된 서드파티 유·무료 기타/베이스 블록(Nembrini Audio 드라이브류, Darkglass 확장 딜레이류 등)의 메타데이터를 인덱싱하되, 사용자의 로컬 보유 블록 목록(`owned_marketplace_blocks.json`)과 대조한다. 보유 중인 블록은 프리셋 컴파일 시 최우선 활용하고, 미보유 블록이 이상적인 경우에는 가장 유사한 KosmOS 기본 내장 블록으로 자동 대체 컴파일한 뒤 추천 알림만 병기한다.

---

## 7. 단계별 구현 로드맵 및 검증 계획

| 단계                                               | 핵심 개발 산출물                                                                                                                                                                 | 주요 기술 스택                                                              | 완료 검증 기준 (KPI)                                                                              |
| :----------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | :-------------------------------------------------------------------- | :------------------------------------------------------------------------------------------ |
| **Phase 1: 오프라인 품질 측정기 구축**                      | $48\text{ kHz}$ 헤드리스 NAM A2 러너, 테스트 신호 세트(`S1`$\sim$`S3`), Gate 0 Cab-Leakage 판별기 및 $Q_{\text{tech}}$ 산출 CLI                                                              | Python 3.12, PyTorch / `neural-amp-modeler`, SciPy, `pyloudnorm`      | 의도적으로 혼입한 Cab-baked 프로파일 검출률 $98\%$ 이상, 에일리어싱 불량 캡처 하위 $10\%$ 자동 격리 확인                      |
| **Phase 2: 고차원($\mathbb{R}^{96}$) 톤 매니폴드 및 진단기** | $\mathcal{S}_{\text{nonlin}}(\mathbb{R}^{64}) \oplus \mathcal{S}_{\text{lin}}(\mathbb{R}^{32})$ 추출기, 수축 마할라노비스 + Post-$\Delta\text{EQ}$ 솔버, 무손실 다차원 진단 뷰(평행 좌표·거리 분해·히트맵) | NumPy, Librosa, `scikit-learn` (`LedoitWolf`), DuckDB/Parquet, Plotly | 차원 축소 없이 계산된 상위 3개 매칭 프로파일(Post-$\Delta\text{EQ}$ 적용)과 레퍼런스 골든 앵커 간 블라인드 ABX 유사도 검증         |
| **Phase 3: Anagram 프리셋 자동 컴파일러**                 | 자연어 Intent Parser, ERB 잔차 직결 $\Delta\text{EQ}$ 매퍼, `anagram-tone-maker` 호환 JSON 생성기 및 WebHID 업로더                                                                          | TypeScript, LLM Structured Output API, WebHID / WebMIDI               | Cab 블록 오삽입 $0$건, 프리셋 전환 시 라우드니스 편차 $\pm 1.0\text{ LU}$ 이내, 실제 Anagram 기기 슬롯 로드 및 씬 전환 정상 동작 |
| **Phase 4: 블록 생태계 동기화 및 수급 검토 (Optional)**       | KosmOS 블록 스키마 Diff 체커, Marketplace 폴백 매퍼 (TONE3000 톤 컨셉 기반 검색·추출 방안은 추후 별도 고민)                                                                                            | WebHID / Metadata Sync Worker                                         | 신규 KosmOS 펌웨어 블록 및 Marketplace 보유 블록 스키마 반영 확인, TONE3000 선별 추출 방향성 추후 정립                    |




---
[note]
- 최종 구현체는 `Python 코어 엔진 + 에이전트 스킬 / MCP` 형태가 될 것.
- 유저 시나리오는
	- NAM 프로파일 평가
	- 톤(레퍼런스) 맵 구축
	- 요구사항에 맞는 NAM 프로파일 제안
	- 요구사항에 맞는 프리셋 설계 및 적용(하드웨어 보정 포함)
	- 등등
- 활용성이 가시화되면 `anagram-tone-maker` 의 측정 및 톤메이킹 비교해서 차용할 수 있음.