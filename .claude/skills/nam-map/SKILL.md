---
name: nam-map
description: NAM A2 프로파일 품질 평가(캐비넷 확인·기술 품질), 아키타입 톤 추천, Anagram 프리셋에 넘길 캡처 정보를 `uv run nam-map` CLI로 수행한다. "Twin 같은 클린 톤 추천", "이 라이브러리 품질 평가", "골든 지정", "TONE3000 후보 검색", "이 톤으로 Anagram 프리셋" 같은 요청에 쓴다.
---

# nam-map 스킬

엔진은 `uv run nam-map …` CLI다. 엔진 안에는 LLM 호출이 없다 — 자연어 해석은 이 스킬(에이전트) 몫이고, 엔진에는 정해진 하위 명령과 인자만 넘긴다.

캡처·아키타입·태그·아키타입 특징·측정·재생 계산을 바꾼 뒤 따라 해야 할 일은 `docs/runbook.md`에 있다.

용어(2026-12-10 사용자 결정): feature(엔진이 잰 측정 원자료 96개) → Metric(feature로 계산한 값 19개, 2-1절) → 아키타입 특징(아키타입마다 고른 Metric과 방향). 코드·명령·저장 키는 `signature`·`descriptor` 그대로다.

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
- 둘 이상에 걸치거나 어디에도 맞지 않으면 **추측하지 말고 되묻는다**(후보 2~3개 제시). 새 아키타입이 필요하면 `archetype add <이름> <설명>`을 제안하고, 사용자가 동의한 뒤에만 실행한다. 설명은 화면에 그대로 보이므로 일반어로 쓰고 끝에 `— 기준 앰프: …`를 붙인다.

## 2. 명령

| 목적 | 명령 |
|---|---|
| 라이브러리 평가(증분) | `uv run nam-map evaluate local/t3k/neural-models-t3k` |
| 조정(순서 고정) | `gate0 calibrate` → `qtech calibrate`. `gate0 calibrate`는 사용자가 정한 뒤에만 실행한다(3절) |
| 캐비넷 확인(Gate 0) 채점·결정 | `gate0 score`(채점 세트 1회 채점 — 사용자가 정한 뒤에만, 한 번만). `gate0 decide <hash> --decision pass\|cab`(확인 필요 결정 — 화면의 버튼과 같다. 사람이 듣고 정한다) |
| 라벨·특징 | `label <hash> amp\|amp_cab\|pedal`(gear_type 대신 쓸 사용자 라벨). `features <hash>`(max_value=1.0 특징 JSON) |
| 결함 회귀(결함 검사의 검증) | `defects run`. 측정 코드가 바뀐 뒤 고정 세트가 지금 규칙과 달라 멈추면 `uv run python scripts/remeasure_defects.py`(기록된 고정 세트를 그대로 다시 잰다, #47) |
| 추천(요구사항 기준 순위) | `recommend <아키타입> [--top N]`(JSON: `archetype`·`terms`·`stale`·`rows[{rank, profile_id, label, tier, fit, term_pct, why, defects, golden}]`, `term_pct` = `terms` 순서의 항목별 후보 중 위치(%)). 화면은 추천(`/archetypes`)의 아키타입 탭. 순위 = 의미 등급 → 소리 점수(그 아키타입 특징 항목의 후보 중 위치(%) 평균). 등급의 저장 값은 `핵심` > `계열` > `약함`이고 화면에는 기준 앰프 > 같은 계열 > 일부만 맞음으로 보인다. 등급은 에이전트가 판정해 넣는다(6절) |
| 아키타입 관리 | `archetype list` · `archetype add <이름> <설명>`(사용자가 동의한 뒤에만, 1절) · `archetype edit <이름> <설명>`(설명 수정) |
| 의미 등급 재료·입력 | `captures [--untagged]` → `tags import <file> [--merge]`(6절) |
| 아키타입 특징 | `archetype signature <아키타입> '<JSON>'` — `[{"label": 보이는 이름, "descriptor": Metric, "prefer": "high"|"low"}]`(통째로 바꾼다, `[]`이면 점수 없음). 새 아키타입은 아키타입 특징을 달아야 소리 점수가 나온다. 시드 여섯 개는 설계서 §4.3 서명(아키타입 특징)을 갖고 시작한다(Funk air·Plexi drive_slope·Djent palm_low는 2026-12-02 실측 방향으로 뒤집었다. 2026-12-09 재확인으로 Clean air는 다시 high로 되돌리고 Clean `palm_upmid`·Djent `palm_high`·`touch_chord`를 더했다). Metric은 2-1절. 아키타입 특징을 바꾸는 순서는 `docs/runbook.md` 4절. 아키타입 특징은 사용자에게 보여 주고 동의를 받은 뒤 넣는다. `label`은 일반어로 쓴다(음악 용어는 괜찮다 — 화면이 Metric마다 들어 보는 법을 호버로 보인다) |
| 프리셋에 넘길 캡처 정보 | `capture <profile_id>`(JSON: `name`·`profile_id`·`file`·`gear`·`output_trim_db`). 캐비넷 확인에서 앰프 전용(pass)이 아니거나 결함 캡처면 오류다. 5절 |
| 페달에 모델 넣기 | `upload <profile_id>`(JSON: `profile_id`·`device_path`·`uploaded`). `capture`가 넘기는 캡처의 TONE3000 톤을 페달의 TONE3000 자리에 넣는다. `device_path`는 `/data/user-files/neural-models-t3k/<tone_id>/<model_id>.nam`. 톤이 페달에 이미 있으면 보내지 않고 `uploaded: false`, 톤은 있는데 그 모델이 없으면 오류다(Suite TONE3000 탭에서 그 톤을 빼야 한다). 페달에 없는 톤을 보낼 때만 `T3K_CLIENT_ID`와 `t3k login` 토큰이 필요하다. 사용자가 요청할 때만, 페달을 USB로 꽂은 채로. WSL에 안 보이면 `upload`가 usbipd-win으로 붙인다(처음 한 번 Windows 관리자 확인 창, Suite가 잡고 있으면 실패 — README 'Anagram에 모델 넣기(WSL)'). 5절 |
| 골든 표시 | `set-reference-ir <wav>` 후 `archetype golden <아키타입> <hash>`(화면에서는 순위 줄의 버튼), 해제는 `archetype ungolden <아키타입> <hash>`. 골든은 추천에서 듣고 고른 캡처의 표시(즐겨찾기)다 — 추천 계산에 쓰지 않고 목록에서 빠지지 않는다. 지정은 사람이 듣고 한다 |
| 로컬 화면(청취·결정) | `set-di <wav>`(기본 DI 클립) 후 `serve` → `http://127.0.0.1:8766/`. `serve`는 화면의 재생 소리를 클립마다 미리 만들어 두고, 5분마다 `evaluate`로 잰 새 캡처(캐비넷 확인 pass·확인 필요)의 소리를 더 만든다(서버 없이 한 번 만들려면 `prerender`). 재생 소리는 feature를 잰 것과 같은 세기로 친 소리다 — 캡처 파일에 `input_level_dbu`가 있으면 DI를 12 dBu 기준으로 맞춰 넣는다. 모두 같은 라우드니스(`render.TARGET_LUFS`)로 맞추고, 그래도 피크가 0 dBFS를 넘는 소리만 따로 낮춘다(화면의 'N dB 낮춰 재생'). `local/di/`의 다른 48 kHz mono WAV는 왼쪽 메뉴(휴대폰은 위쪽 막대)의 '들을 클립'에서 골라 듣는다. 화면은 추천(`/archetypes`)·라이브러리(`/`)·캐비넷 확인(`/gate0`)·안내(`/guide`) 넷이다. 캐비넷 확인 화면(`/gate0`)의 '기준 예시'는 `local/gate0_reference/`의 `amp/*.nam`(앰프 전용 캡처)·`amp_cab/*.nam`(풀 리그 캡처 — Amp + Cab)·`cab_ir/*.wav`(선택 — 이름순 첫 파일을 앰프 전용 캡처에 한 번 더 걸어 합성)에서 읽는다. 두 폴더에서 이름이 같은 파일은 같은 앰프로 보고 한 카드에 묶는다(이름순). 이 폴더는 라이브러리 경로 밖에 둔다(점수·추천에 들지 않는다) |
| 리포트(집계만) | `report --out <파일.md>`(기본 경로 없음) |
| TONE3000 | `login`·`search`·`download`는 환경 변수 `T3K_CLIENT_ID`(Publishable key)가 필요하다. **사용자가 터미널에서** `t3k login`(브라우저 로그인) → `t3k search --query … --archetype … --candidates <file>` → **사용자가 터미널에서** `t3k approve --candidates <file>`(목록을 보고 '승인' 입력) → `t3k download --candidates <file>` |

### 2-1. Metric(아키타입 특징에 쓸 수 있는 이름)

| Metric | 뜻 |
|---|---|
| `thd-30`·`thd-20`·`thd-10`·`thd-3` | 입력 −30/−20/−10/−3 dBFS에서 고조파 왜곡(dB). 클수록 많이 깨진다 |
| `thd_max` | 네 레벨 중 가장 큰 왜곡 |
| `drive_slope` | `thd-10` − `thd-30`. 세게 칠수록 왜곡이 느는 정도 |
| `even_odd-20`·`even_odd-10`·`even_odd_avg` | 짝수차 − 홀수차 배음(dB). 클수록 짝수차 우세 |
| `palm_low` | 60~250 Hz 팜뮤트 저음이 남는 시간(log10 τ). 작을수록 저역이 빨리 끊긴다(타이트) |
| `palm_upmid`·`palm_high` | 1~4 kHz·4~12 kHz 팜뮤트 소리가 남는 시간(log10 τ). 작을수록 빨리 끊긴다 |
| `touch_chord` | 코드 자극을 1 dB 세게 칠 때 출력 스펙트럼 중심(50 Hz~12 kHz)이 올라가는 비율(%). 양수면 세게 칠수록 밝아지고 음수면 어두워진다 |
| `low`·`lowmid`·`mid750`·`upmid`·`bite`·`air` | 60~150·300~630·620~1000·1500~3400·2500~4300·6000~11500 Hz 응답 모양(100 Hz~6 kHz 평균 대비 dB) |

자극 세기는 위 값 그대로이고, 캡처 파일에 `input_level_dbu`가 있으면 12 − `input_level_dbu` dB만큼 옮겨 잰다(같은 세기로 친 소리로 비교).

## 3. 규칙

- `recommend`의 `rows`가 비어 있으면 그 아키타입 태그가 붙은 캡처가 라이브러리에 없다. 추천을 지어내지 말고 태그가 필요하다고 그대로 전한다(`tags import`). 골든이 없어도 추천은 나온다.
- 골든 지정·캐비넷 확인 필요 결정은 **사람이 듣고** 한다. 에이전트가 대신 답하지 않는다.
- `gate0 calibrate`·`gate0 score`는 사용자가 정한 뒤에만 실행한다. 채점 세트는 한 번만 쓴다.
- 결함 검사는 엔진이 한다(청취 없음). 결함 지표(화면 이름: `asr_db` 앨리어싱 · `ring_peak_db` 링잉 · `tail_dropout_ratio` 꼬리 끊김)가 선 이상인 캡처는 순위와 점수 없이 목록 끝에 나오고 골든으로 지정할 수 없다. 지정이 거부되면 오류에 나온 지표 이름을 그대로 전한다.
- 다운로드: `t3k approve --candidates <file>`은 사용자가 터미널에서 직접 실행한다. 엔진이 후보 목록을 보여 주고 '승인'을 입력받아야 기록하며, 터미널이 아니면(에이전트·파이프) 거부한다. 에이전트는 명령을 알려 주기만 한다. 승인 없이 `t3k download`를 부르지 않는다(엔진도 막는다). 후보는 아키타입당 최대 20개.
- 한 화면의 재생은 모두 그 화면에서 고른 DI 클립 하나로 한다.
- 기준 IR이 설정되지 않았으면 청취 관련 명령은 에러다. 아무 IR로나 대신하지 않는다. 기준 IR 1순위인 69Mars412 GRN은 톤 82871의 710732다(#23 — TONE3000 공개 톤 페이지의 모델 ID 기준이며, 파일 바이트 대조는 못 했다).
- 모델·IR·모델별 결과는 `local/`에만 둔다. 사용자에게 보여 주는 것은 괜찮지만, 커밋·PR에는 집계만 넣는다.

## 4. 결과 요약 규칙

- 추천: 후보마다 순위·이름·등급·소리 점수(`fit`)·등급의 근거(`why`)를 한 줄로, 골든이면 표시한다. 순서는 등급이 먼저, 그다음 점수다. 점수에 쓴 아키타입 특징 항목(`terms`)을 함께 말하고, 점수는 귀로 확인하지 않은 값이라고 밝힌다.
- 결함 캡처(`rank`가 null)는 걸린 지표와 함께 따로 말한다. `stale`이 0이 아니면 라이브러리에서 빠져 건너뛴 태그 수를 말한다.
- 리포트의 상태(통과 / 미통과 / 미검증(사용자 필요) / 폐기(사용자 결정))는 그대로 옮긴다. "미검증"이나 "폐기"를 통과로 바꿔 말하지 않는다.
- 제외·실패·확인 필요 항목은 개수와 사유를 함께 말한다.

## 5. 프리셋 인계 — Anagram

2026-12-01 사용자 결정: "nam-map에서 프로파일 선택 + … + anagram-tone-maker로 anagram 조작하기" 구조로 진행한다. 1단계 스펙의 "참고만 하고 의존하지 않는다(독립 구현)"는 이 결정으로 바뀌었다. nam-map 코드는 그 저장소를 import하지 않는다.

프리셋 작성·검증·미리 듣기·저장·측정은 anagram-tone-maker(github.com/basster6/anagram-tone-maker, 커밋 6469cc7 기준)의 절차를 따른다. 그 저장소는 고치지 않는다. 그쪽 도구는 MCP 서버 `anagram-tone-maker`가 등록돼 있으면 그것으로 부르고, 아니면 그 클론에서 `.venv/bin/python tools/cli.py`로 부른다. 어느 쪽이든 먼저 그쪽 `SKILL.md`(MCP로는 `read_guide("skill")`)를 읽는다. nam-map이 넘기는 것은 아래뿐이다.

1. 사용자가 `recommend` 순위에서 고른 캡처. 결함 캡처(`rank`가 null)는 `capture`가 거부한다.
2. `capture <profile_id>`의 값.
   - `file`: `<tone_id>/<model_id>.nam`(TONE3000 톤·모델 ID).
   - `name`: 사람에게 보일 이름(톤 제목 / 캡처 이름, 태그가 있으면 태그의 이름). 화면과 같은 이름이다.
   - `gear`: `.nam` 메타데이터의 장비 정보. 캡처와 맞지 않는 일이 많아(예: Mesa 캡처에 TS9) 사람에게 장비 이름으로 말하지 않는다.
   - `output_trim_db`: 서브모델별 NAM 로더 Output 값(dB). 늘 0 dB(블록 기본값 — 캡처 원래 크기)다. 크기 맞춤은 프리셋 쪽이 INPUT·다른 블록과 함께 한다(2026-12-10 사용자 결정). `0.5` ≈ Lite, `1.0` ≈ Full(블록의 `SlimSize`)은 추정이다.
3. 아키타입 설명(`archetype list`)과 그 순위 줄의 `why`.

기타 체인 규칙. 그쪽 안내(블록 고르는 법은 베이스 기준)와 겹치면 이것이 앞선다.
- 순서(설계서 §5.3): 노이즈 게이트 → 컴프레서 → 프리 드라이브 → NAM → Parametric EQ → 모듈레이션 → 딜레이 → 리버브.
- 앰프 리턴으로 가는 잭 출력 경로에는(설계서 §5.2) 캐비넷·IR 블록을 넣지 않는다. 사용자가 FOH 동시 송출을 요청할 때만 NAM 뒤에서 나눠 XLR 쪽에만 넣는다.
- NAM 뒤 EQ는 평탄에서 시작한다. 설계서 §5.2의 ΔEQ는 골든과의 거리로 맞추는 방식이라 폐기와 함께 기준 곡선이 없다.
- 그쪽 첫 실행 설정(`rig.yaml`)에서 사용자에게 확인할 체인: 기타 → Anagram → 진공관 인헨서 → 앰프 리턴 → 실제 기타 캐비넷(설계서 §1.2).

NAM 블록 기본값 — TONE3000 NAM Loader(`urn:darkglass:neural:tone3000`). 2026-12-05 사용자 지시: "기기의 TONE3000 블록 사용이 기본값이 되도록 해." 사용자가 다른 블록을 요청할 때만 바꾼다.
- 모델: `upload`가 돌려준 `device_path`를 블록의 모델 속성(`properties`의 `"1"`) `value`로 둔다. 속성의 `name`·`uri`는 TONE3000 NAM Loader를 쓰는 페달 프리셋에서 그대로 옮긴다. 그런 프리셋이 없으면 Neural Pedal 항목(그쪽 `reference/examples/1.json`: `"name": "Neural Model"`, `"uri": "urn:darkglass:neural:pedal#model"`)을 본떠 `urn:darkglass:neural:tone3000#model`로 쓰고, 추정이라고 밝힌다.
- `OUTPUT`: `output_trim_db`에서 `SlimSize`와 같은 서브모델의 값(지금은 늘 0 dB. Full ≈ `1.0`, Lite ≈ `0.5` — 추정). `SlimSize` 기본값은 Full이다.

확인 전 — 지어내지 않는다.
- TONE3000 NAM Loader의 모델 속성(`#model`은 Neural Pedal을 본뜬 추정 — 기기 블록 목록에는 속성이 없다)과, `upload`로 넣은 톤을 그 블록이 읽는지. Suite로 넣은 톤을 쓰는 페달 프리셋을 읽어 확인한다. 그쪽 검증기는 모델 참조를 검사하지 않는다.
- `.nam`을 페달에 넣는 길은 nam-map `upload`다(2026-12-05 — 그쪽 도구에는 올리기 동작이 없다). Suite가 TONE3000 탭에서 톤을 보내는 순서(HID 톤 목록 확인 → `open_file_receiver` → USB 시리얼로 `<tone_id>.zip`)를 따랐지만 페달에서 아직 돌려 보지 않았다 — 톤 전체를 보내므로 첫 전송은 사용자가 지켜보며 페달에 없는 작은 톤으로 한다. 장치 명령 전에는 Suite를 끈다.
- 슬롯 저장은 사용자가 슬롯을 정해 요청할 때만 한다.
- nam-map 화면은 8766, 그쪽 스튜디오(`tools/cli.py studio`)는 8765를 쓴다.

## 6. 의미 등급 매기기(태그)

엔진은 판정하지 않는다. 에이전트가 판정해 `tags.json`에 넣는다.

1. `captures --untagged > local/<파일>.json`으로 아직 판정하지 않은 캡처를 본다(전체 `captures`는 300 KB쯤이라 파일로 받는다). `evaluate`로 측정하고 캐비넷 확인에서 앰프 전용으로 판정된 캡처만 나온다. 확인 필요 캡처와 페달 캡처는 나오지 않는다. 측정 안 된 포함 캡처가 하나라도 있으면 `captures`·`tags import`·`recommend`는 멈춘다 — `evaluate`를 먼저 돌린다.
   - `tone`·`model`: TONE3000 톤 제목·모델 이름. 채널·세팅·앞단 페달·캡처 구간이 흔히 들어 있다. 이름 파일(`tone.json`·`models.json`)은 새로 받는 톤이면 `t3k download`가 톤 폴더에 쓴다. 그 전에 받은 톤은 2026-12-02에 로컬 TONE3000 자료로 채웠다. `null`이면 이름 없이 판정하지 않고 사용자에게 알린다.
   - `gear`(`.nam` 메타데이터), `sound`(2-1절 Metric), `defects`, 지금의 `label`·`tags`.
2. 아키타입마다 등급을 정한다. 기준 앰프는 `archetype list`의 설명('기준 앰프: …')에 있다. `tier`에는 저장 값을 쓴다(화면 이름은 괄호 안).
   - `핵심`(기준 앰프): 기준 앰프 회로 그 자체.
   - `계열`(같은 계열): 근거 있는 계보(그 회로를 이은 모델, 그 앰프로 알려진 아티스트 톤). 근거는 웹 검색으로 확인한다(`t3k search`가 아니다).
   - `약함`(일부만 맞음): 이름·소리 중 일부만 맞는다.
   - `why`에 근거를 한 줄로 적는다. 화면에 그대로 보이므로 일반어로 쓴다(예: '저왜율' 대신 '왜곡 적음'). 어디에도 맞지 않으면 `"tags": []`로 넣는다(판정했다는 기록).
3. `tags import <file> --merge`로 넣는다. 준 캡처만 바뀌지만 그 캡처의 항목은 통째로 바뀐다. 태그를 더할 때는 `captures`가 돌려준 `label`과 기존 `tags`를 모두 다시 보내고 새 태그를 붙인다(빠뜨리면 다른 아키타입 태그가 지워진다). `--merge`가 없으면 파일 전체가 바뀐다.
   - 형식: `{profile_id: {"label": 보이는 이름, "tags": [{"archetype", "tier", "why"}]}}`. 한 캡처가 여러 아키타입에 있어도 된다.
4. 새 아키타입을 만들면 `captures` 전체를 다시 훑어 그 아키타입 태그를 더한다.
5. 판정 목록 파일은 `local/`에만 둔다. 판정은 사용자 확인 전 제안이라고 말한다.
