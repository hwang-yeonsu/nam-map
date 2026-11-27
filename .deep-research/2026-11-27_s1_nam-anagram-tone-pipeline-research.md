# 외부 조사: nam-anagram-tone-pipeline

- 대상 스펙: `.amplified/2026-11-27_s1_nam-anagram-tone-pipeline.md`
- 조사일: 2026-11-28 (deep-research 워크플로우 wf_527e8b0c-e5f; 소스 15개 fetch, 주장 53개 추출, 25개 3인 검증 → 21 확인 / 4 반박)
- 한계: 근거 대부분이 벤더 1차 문서이며 시점 의존적이다(약관 효력일 2026-11-17 표기). "페이지에 X가 없다"류 부정 주장은 요약 fetch에 의존한다.

## 질문 (falsifiable)

| ID | 질문 | 대응 스펙 항목 | 판정 |
|----|------|----------------|------|
| Q1 | 개인 계정으로 client credential을 받아 검색 API(gear=amp, 다운로드순)를 직접 쓸 수 있는가, Select(OAuth)만 허용되는가? 사용자 요청으로 받은 모델의 로컬 보관·반복 평가가 약관의 캐싱 금지에 걸리는가? 분당 100 요청이 맞는가? | #9, 위험(TONE3000 접근·약관 해석), #21·#23 다운로드 | 부분 확인, 핵심 둘은 미해결 |
| Q2 | SlimmableContainer `max_value` 0.5/1.0이 Lite/Full 중 무엇이며 페달 기본값은? Python 구현 출력이 NeuralAmpModelerCore와 수치 일치한다는 근거가 있는가? | #19, #20, 미검증 가정 1의 남은 위험 | 구조는 확인, 매핑·일치는 미확인 |
| Q3 | 신호만으로 앰프 전용과 캐비넷 포함 캡처를 구분한 선례가 있는가? 5.5~14 kHz 기울기 < −18 dB/oct, 켑스트럼 0.4~4 ms 피크가 근거 있는가? 앰프 전용 오탐 사례는? | #13 (Gate 0 신호 규칙) | 사실상 미답 |

## Q1. TONE3000 접근·약관

**확인된 것**
- 공식 문서는 OAuth 2.0 + PKCE만 기술한다. 리디렉트 흐름(S256, `prompt` 생략 / `select_tone` / `load_tone`)과 RFC 8628 Device Authorization(로그인 전용)이다. client-credentials grant는 문서에 없다. 독립 통합은 `select_tone`/`load_tone` 흐름으로 안내된다. (https://www.tone3000.com/api, https://www.tone3000.com/api/terms) — 3-0
- 검색 `GET /api/v1/tones/search`는 `gears` 필터(`amp`, `amp-cab`, `pedal` 등, 언더스코어 결합)와 `sort=downloads-all-time`을 지원한다. `page_size` 기본 10, 최대 25. 기본적으로 "heavily rate-limited"이고 검색 한도 수치는 공개되지 않았으며 문서는 Select 흐름을 권장한다. 상용 사용은 지원팀 문의. (https://www.tone3000.com/api, https://docs.rs/tone3000) — 3-0
- 기본 한도 **분당 100 요청**이 맞다. 상향은 지원팀 메일. 약관 본문은 "Respect rate limits and do not circumvent them"만 있고 수치가 없다. — 3-0
- 토큰: access token은 `expires_in`만 있고 고정 수명 미공개, refresh token은 "long-lived"(기간 미명시), device code는 600 s. — 3-0
- 약관: "Do not bulk download, scrape, mirror, or cache the TONE3000 catalog." / "Only download models when a user requests them." 사전 탑재·번들링은 서면 허가 필요. 다운로드 zip URL은 1시간 후 만료되므로 저장하지 말라고 권고. `model_url`은 인증 사용자가 접근 가능한 톤에만 동작. 톤 전체 zip은 파트너 전용(아니면 403). (https://www.tone3000.com/api/terms, https://www.tone3000.com/api) — 3-0

**미해결**
1. **개인 계정의 직접 검색 호출 가능 여부.** 문서가 서버 전용 secret key(`t3k_cs_...`)를 Bearer로 쓰는 직접 호출을 언급해 배제되지 않는다. 반면 "모든 엔드포인트가 사용자 OAuth 로그인을 요구한다"는 주장은 1-2로 **반박**됐고, 공개 키(`t3k_pub_...`)가 OAuth client_id라는 주장은 0-3으로 **반박**됐다. 따라서 이 두 주장에 기대지 말 것.
2. **로컬 보관 후 반복 평가가 "cache" 조항에 걸리는가.** 약관은 사용자별 로컬 사본에 대해 침묵한다. 서면 확인이 필요하다(support@tone3000.com).

**스펙에 주는 함의**
- #9의 폴백("Select 흐름에서 사용자가 직접 고르기")을 설계에 미리 열어 둘 것. 검색 한도가 따로 빡빡할 수 있어 아키타입당 후보 ≤ 20개·`page_size` ≤ 25 제약과는 맞는다.
- 클라이언트 목은 `RateLimited { retry_after }` 형태의 실패 의미와 1시간 만료 다운로드 URL(저장 금지)을 반영할 것. (docs.rs/tone3000 크레이트가 이 오류 의미를 노출)

## Q2. NAM A2 슬리머블 추론

**확인된 것**
- SlimmableContainer는 일반 WaveNet 서브모델을 그대로 담는다. 채널 수는 달라도 되며 kernel_size·dilations·activations·head_scale은 같아야 한다. 서브모델을 각각 독립 WaveNet으로 로드하는 로컬 스파이크와 일치한다. (https://neural-amp-modeler.readthedocs.io/en/stable/tutorials/packed-training.html) — 3-0
- `max_value`는 `export.container_max_values`가 쓰는 **선택 임계값**이다(균등 분할 또는 오름차순 명시 목록, 마지막은 항상 1.0). 서브모델이 둘이면 균등 시 0.5와 1.0이 나온다. Lite/Full이라는 이름표가 아니다. — 3-0, confidence medium (0.5는 "uniform"에서의 추론)

**미확인**
- 0.5/1.0 ↔ Lite/Full 대응, 페달·플러그인의 기본 크기: 문서·논문·TONE3000 블로그 어디에도 없다. NeuralAmpModelerCore·플러그인 소스 확인이 필요하다. (논문 arXiv:2511.07470의 세부를 서술한 주장은 0-3으로 반박됐으므로 인용 금지.)
- Python ↔ NeuralAmpModelerCore 수치 일치: 업스트림의 일치 테스트·이슈 근거는 찾지 못했다. 서드파티 Rust 포트 nam-rs가 "Python/C++ 구현과 샘플당 1e-5 이내"를 설계 계약으로 두고 Python 생성 픽스처의 `tests/parity.rs`로 강제한다고 밝히나, 이는 간접·2차 증거이고 통과 여부는 검증되지 않았다. (https://docs.rs/crate/nam-rs/latest) 다른 Rust 포트는 NAMCore 또는 f64 오라클과만 비교한다.

**스펙에 주는 함의**
- #19: 두 서브모델 모두를 측정 대상으로 두고 `max_value`로 구분해 기록하는 것이 안전하다("Lite/Full" 표기는 확인 전까지 가정으로 표시).
- 미검증 가정 1의 남은 위험은 그대로 남는다. 해소하려면 NeuralAmpModelerCore를 직접 빌드해 같은 입력을 돌려 보는 별도 확인이 필요하다(이 세션 범위 밖).

## Q3. 캐비넷 검출 신호 규칙 선례

검증을 통과한 근거는 약하다.
- 기타 스피커의 유효 응답은 대략 100 Hz~5 kHz이고, 비공식 측정 한 건(Celestion H30 Match EQ)에서 5 kHz 위로 30 dB 이상 떨어진다. dB/oct 기울기 수치는 없고 기준 레벨도 불명확하다. (https://troygrady.com/2014/02/04/hail-the-cab-building-a-custom-2x12-cabinet/) — 3-0, confidence low
- 켑스트럼 0.4~4 ms 피크의 근거, 신호만으로 앰프 전용/캐비넷 포함을 구분한 선례, 앰프 전용 오탐 사례(페달·앰프 시뮬의 고역 롤오프 등)는 **확보하지 못했다.** bonedo 글(https://www.bonedo.de/artikel/impulse-responses-und-gitarrenboxen/)에 관한 주장(마이크 거리 ≈ 20 cm가 0.4~4 ms 창보다 짧고 켑스트럼 근거가 없다는 내용)은 검증에서 0-3으로 반박되어 어느 쪽 근거로도 쓰지 않는다.

**스펙에 주는 함의**
- #13의 임계값(−18 dB/oct, θ_cep)은 문헌 근거가 없으므로 스펙대로 합성 양성·조정용 앰프 전용 분포로만 정당화해야 한다. 선례가 있다고 주장하지 말 것.
- 이 질문은 외부 조사로 닫히지 않는다. 로컬 `local/` 실측(amp_cab 16개, 예비 실측)으로 다뤄야 한다.

## 남은 열린 질문 (사용자·실측 필요)
1. 로컬 사본 반복 평가가 "do not cache"에 해당하는가 — TONE3000 지원팀 서면 확인.
2. secret key(`t3k_cs_...`)로 개인 계정이 `/tones/search`를 직접 호출 가능한가, 실제 검색 한도는? — 지원팀 확인 또는 계정에서 직접 확인(사용자 필요).
3. NeuralAmpModelerCore에서 `max_value` 0.5/1.0이 선택하는 서브모델과 페달 기본값.
4. Python ↔ C++ 출력 ESR 비교.
5. 스펙트럴 틸트·켑스트럼 기반 캐비넷 검출의 문헌과 앰프 전용 오탐 사례.

## 반박되어 본 보고서에서 제외한 주장
- "모든 엔드포인트가 사용자 OAuth 로그인을 요구해 앱 전용 접근이 없다" (1-2)
- "`t3k_pub_...`는 공개 키이며 OAuth client_id다 / 크레이트는 PKCE만 지원한다" (0-3)
- slimmable 논문의 너비 절단·랜덤 샘플링 서술 (0-3)
- bonedo 글이 켑스트럼 검출을 뒷받침한다는 주장 (0-3)

## 출처
- https://www.tone3000.com/api (1차)
- https://www.tone3000.com/api/terms (1차)
- https://docs.rs/tone3000 (2차, 서드파티 크레이트)
- https://neural-amp-modeler.readthedocs.io/en/stable/tutorials/packed-training.html (1차)
- https://arxiv.org/html/2511.07470v1 (1차; 세부 주장은 미사용)
- https://www.tone3000.com/blog/a2-next-generation-neural-amp-modeler (블로그; 매핑 정보 없음)
- https://docs.rs/crate/nam-rs/latest , https://docs.rs/crate/nam-rs/0.4.0/source/NOTICE (2차)
- https://docs.rs/crate/NeuralAmpModeler-rs/0.1.0/source/docs/audio_fidelity_map.md (2차)
- https://troygrady.com/2014/02/04/hail-the-cab-building-a-custom-2x12-cabinet/ (블로그)
- https://www.bonedo.de/artikel/impulse-responses-und-gitarrenboxen/ (블로그; 켑스트럼 근거 없음)
