# nam-map 실행 브리프

이 레포에서 일하는 모든 세션이 읽는 **실행 환경 사실과 사용자 지시**다.

## 컨셉 — 사용자 결정 (2026-11-29 ~ 11-30, 따옴표 안은 원문)
- 목적: "애초에 목적이 방대한 NAM 프로파일을 레퍼런스(아키타입)별로 분류하고 가장 근접한(기술적+의미적+경험적) 프로파일을 추천 받는 거야. 그걸 기반으로 차후 구현할 프리셋 제작까지 이어지는 거고."
- 추천: "추천이란 골든과 닮은 다른 캡처를 찾는 게 아니고 요구사항에 가장 핍진한 순서대로 서열화해서 상위를 보여주는 거라니까?" / "기술적 엔진과 의미적 검색을 통한 추천이 서열화의 기준이야."
- 골든: 즐겨찾기 표시다("그렇게 하면 골든은 즐겨찾기 정도 개념인건가?" — 그렇다). 서열 계산에 쓰지 않는다.
- 폐기("이제 필요 없다고 판단되면 폐기해"): 골든과의 거리로 닮은 캡처를 찾던 옛 추천, 숨긴 골든·대리 검증, 블라인드 청취, 청취 순위상관. 다시 만들지 않고, 사용자 할 일로 안내하지 않는다.
- 구현: 서열은 `src/nam_map/ranking.py`(의미 등급 핵심 > 계열 > 약함 → 소리 점수), 명령은 `nam-map recommend`, 화면은 `/archetypes`. 의미 등급은 에이전트가 캡처 이름·회로 계보를 해석해 `local/state/tags.json`에 넣는다.
- 프리셋(2026-12-01): "nam-map에서 프로파일 선택 + (프리셋 짜는 건 양쪽 어디일지 모름) + anagram-tone-maker로 anagram 조작하기" → "이거 진행해." 프리셋은 "comp, eq, delay 등 모든걸 포함한" 전체 체인이고, "베이스가 아닌 기타용"이다. Anagram 조작(블록 조회·작성·검증·미리 듣기·저장·측정·마켓)은 워크스페이스의 anagram-tone-maker 클론(basster6, MIT, 커밋 6469cc7)으로 하고, 그 저장소는 고치지 않는다. nam-map 코드는 그것을 import하지 않는다. 넘기는 것은 `nam-map capture` 출력과 스킬 5절의 기타 체인 규칙이다. 2026-12-10: "프리셋에 넘기는 출력은 그쪽에서 프리셋 인풋 게인과 다른 블록들 간 상호작용도 있으니까 여기서는 캡처 선택 후 전달까지만" → `capture`의 Output 값은 0 dB(블록 기본값)로 넘긴다.
- 모델 넣기(2026-12-05): "wsl에서 넣도록 구현할 건데, anagram-tone-maker에도 관련 내용은 없지? 없으면 nam-map에 신규 기능으로 추가하고 PR 올려." → `nam-map upload <profile_id>`(Suite가 쓰는 HID `open_file_receiver` + USB 시리얼 전송, 표준 라이브러리만). 이어서 "`winget install usbipd` 설치까지는 했는데 이후 과정은 윈도우쪽에서 하는 일 없게 개선해." → `upload`가 WSL에서 usbipd-win을 불러 페달을 붙인다(Windows에 남는 일은 처음 한 번 관리자 확인 창). 같은 날 #51에서 "기기의 TONE3000 블록 사용이 기본값이 되도록 해." → `upload`는 Suite TONE3000 탭처럼 톤 단위로 `neural-models-t3k/<tone_id>/<model_id>.nam`에 넣고(페달에 없는 톤은 TONE3000 API에서 톤 정보를 받는다), 프리셋의 NAM 블록 기본값은 TONE3000 NAM Loader다(스킬 5절). 그 밖의 Anagram 조작은 위대로 anagram-tone-maker로 한다.
- 1단계 요구사항 명세(아래에서 '스펙')와 구현 계획(아래에서 '계획')은 2026-11-27 문서다. 원래 `.amplified/`와 `.omc/plans/`에 있었는데 작업 폴더에서 사라져 있어, 2026-12-01에 git 스냅샷에서 `local/archive/spec/`으로 되살렸다. 스펙이 요구하는 옛 추천·숨긴 골든·블라인드 청취는 위 결정으로 폐기됐고, "참고만 하고 의존하지 않는다(독립 구현)"는 위 프리셋 결정으로 바뀌었다.

## 사용자 지시 (2026-11-28)
- **가능한 범위에서 실측한다.** 합성 신호 단위 테스트에 더해, 아래 `local/` 데이터로 엔진을 실제로 돌려 인수 조건별 수치를 낸다.
- 에이전트가 실측할 수 없는 항목(사람 청취 — 골든 표시·Gate 0 확인 필요 청취, TONE3000 실계정 OAuth·검색·다운로드)은 리포트에 **"미검증(사용자 필요)"**으로 남기고 통과로 주장하지 않는다. (2026-12-01: 폐기된 청취 순위상관·블라인드 청취를 이 목록에서 뺐다.)

## 로컬 실측 데이터 — `local/` (gitignore, 커밋·푸시 금지)
- `local/t3k/neural-models-t3k/<tone_id>/<model_id>.nam` — 870개, 104톤(2026-12-10 집계). 처음 428개는 사용자가 Darkglass Suite로 받은 TONE3000 캐시의 로컬 복사본이고, 2026-11-29에는 사용자 승인으로 TONE3000 Favorites에서 더 받았다. 2026-11-30 사용자 지시로 부적합 앰프 캡처 31개를 뺐다(파일은 `local/archive/backup/` 아래 `removed/`). 그 뒤로도 사용자가 그때마다 승인한 톤을 받았다(예: 2026-12-09 서명 확인용 32톤 229개).
  - 전부 `architecture: "SlimmableContainer"`(A2), `version: "0.7.0"`, `sample_rate: 48000`.
  - `metadata.gear_type`: amp 607 · pedal 234 · amp_cab 17 · studio 10 · 없음 2. 거의 모든 파일에 있는 metadata 키: date, gain, gear_make, gear_model, gear_type, loudness, tone_type. 입력 기준 `input_level_dbu`가 적힌 파일 377개.
  - 캡처를 더하거나 빼면 이 집계를 새 날짜로 다시 센다(`docs/runbook.md` 2절).
- `local/t3k/irs-t3k/<tone_id>/<model_id>.wav` — 11개.
  - 톤 82871(TJ3 Gen 3 IR Pack): 710022 · 710024 · 710732 (48 kHz, mono, 24-bit, 24000 샘플). 기존 프리셋 캐비넷 블록이 쓰는 파일은 710732.
  - ID → IR 이름 매핑은 로컬 파일(zip 목록·Suite 설정·WAV 헤더)에는 없고 TONE3000 공개 톤 페이지(https://www.tone3000.com/tones/82871)에 있다(2026-11-28 확인): 710732 = `TJ3 69Mars412 GRN 121-545`(마샬 4x12 그린백), 710024 = `TJ3 70ORNG412 H30 121-545`, 710022 = `TJ3 66AC30 SLVR 121-545`. 근거는 모델 ID 일치다(바이트 대조는 못 했다). 사용자가 710732를 기준 IR로 지정했다(`local/state`).
  - 그 외 2129(2개), 27465(4개), 88860(2개, 10 s·20 s). 포맷·샘플레이트가 섞여 있다(float32, 32-bit PCM 44.1 kHz, WAVE_FORMAT_EXTENSIBLE, 24-bit 48 kHz).
- `local/di/*.wav` — 청취용 DI 클립(48 kHz mono). 공개 데이터셋에서 잘라 왔고 출처·라이선스는 `local/di/SOURCE.md`에 있다. 화면에서 클립을 골라 듣는다.
- `local/design/nam_a2_darkglass_anagram.md` — 스펙이 참조하는 설계서 v0.2.1 원문(§3 Q_tech·Gate 0, §4.2 특징 공간, §4.3 아키타입 6개). 스펙이 "미승인 제안"으로 표시한 항목은 그대로 제안으로 다룬다.
- `local/archive/` — 지금 쓰지 않지만 남겨 두는 것을 모은 한곳(상태 백업, 뺀 캡처, 끝난 분석, 1단계 명세). 폴더별 설명은 그 안의 `README.md`. 새 백업도 `local/archive/backup/<시각>_<이유>/`에 둔다.

## 미검증 가정 1 — 실측 결과 (2026-11-28, 래퍼 세션 스파이크)
- 환경: `neural-amp-modeler` 0.13.0(PyPI), torch 2.15 CPU, Python 3.12.
- `nam.models._from_nam.init_from_nam`은 코드상 `Linear`/`WaveNet`/`LSTM`만 받는다 — `SlimmableContainer`를 그대로 넣으면 KeyError.
- A2 파일 구조: `config.submodels = [{max_value: 0.5, model: <WaveNet .nam dict>}, {max_value: 1.0, model: ...}]`, 최상위 `weights`는 빈 리스트. 서브모델마다 `init_from_nam(sub["model"])` 하면 로드된다. 0.5 ≈ Lite, 1.0 ≈ Full로 추정(미확인).
- 로컬 428개 × 서브모델 2개 전부 로드·48 kHz 추론 성공(출력 길이 = 입력 길이, 전부 유한값). CPU 실시간 배율(처리 시간/오디오 길이) 중앙값 0.043, p90 0.055, 최대 0.105. 수용장 6347 샘플.
- 남은 위험: 파이썬 구현의 출력이 페달(NeuralAmpModelerCore)과 같은지는 확인하지 않았다.

## 규칙
- 실측은 `local/` 데이터로만 한다. **TONE3000에서 모델·IR을 내려받는 것은 사용자가 그때 승인한 톤만이다**(사용자 승인 전 다운로드 금지 인수 조건 + 약관). 2026-11-29에 사용자 승인으로 Gate 0 기준 예시와 Favorites를 받았다 — 그 승인은 그 건에 한한다. 일괄 수집은 하지 않는다. TONE3000 클라이언트는 실제 API의 실패 의미를 따르는 목으로 테스트한다.
- 모델·IR·모델별 측정 결과는 `local/` 아래에만 쓴다. 커밋하는 리포트와 PR 본문에는 집계 수치만 넣는다(모델별 점수·목록 금지).
- Gate 0: 로컬 amp_cab 캡처(2026-12-10 17개)는 스펙의 채점 세트(실제 풀리그 약 50개)가 아니다 — 예비 실측으로만 보고한다. 앰프 전용 조정용/채점용 분할은 임계값 조정 **전에** 결정적으로(예: content hash) 고정하고, 채점용은 조정에 쓰지 않는다.
- 오디오 테스트 픽스처는 코드로 합성한다(`*.nam`·`*.wav`는 gitignore 대상).
- 캡처·아키타입·태그·서명·측정·재생 계산이 바뀌면 `docs/runbook.md`의 그 절을 따라 뒤따르는 일까지 한다.

## 헤드리스 세션 규칙
- 서브에이전트(Agent 도구)는 `run_in_background: false`로만 띄운다. 병렬이 필요하면 한 메시지에 Agent 호출을 여러 개 넣는다. 헤드리스(`claude -p`) 세션은 턴이 끝나는 순간 종료되고, 돌던 백그라운드 에이전트도 함께 죽는다. 2026-11-28 autopilot 1회차가 M3·M4 에이전트를 백그라운드로 띄운 채 "완료 알림이 오면 이어서 하겠다"로 턴을 끝내, 그 작업이 미완성으로 남았다.
- "나중에 이어서 하겠다"로 턴을 끝내지 않는다. 다음 턴은 오지 않는다.
- 구현을 이어받는 세션은 시작할 때 `git log --oneline`과 `git status`로 끝난 이정표를 확인하고, 끝나지 않은 첫 이정표부터 이어서 한다. M0부터 다시 하지 않는다. `wip:` 커밋은 미완성 작업이다.
- 구현을 맡은 세션은 계획 §0 머지 바를 모두 채울 때까지 끝내지 않는다. 파일을 바꾼 세션은 끝내기 전에 `git status`가 비었는지 확인한다. 커밋하지 않은 변경은 다음 단계로 넘어가지 않는다.

## 환경
- WSL2 Linux, 20 cores, RAM 15 GB, GPU RTX 3060 Laptop 6 GB. 시스템 python은 3.10 → uv 관리 Python 3.12+를 쓴다.
- 헤드리스 세션 허용 명령: `git add/commit/status/diff/log/show`, `uv run/sync/add/init/lock/remove/python`. 그 밖의 Bash는 무음 거부된다.
