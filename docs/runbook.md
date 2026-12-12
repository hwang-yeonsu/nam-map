# 바뀐 뒤 할 일

데이터나 코드가 바뀐 뒤 무엇을 다시 해야 하는지 적는다. 사건마다 한 절이고, 위에서 아래로 한다.
**자동**은 코드가 알아서 하니 확인만 하고, **수동**은 직접 한다. 명령은 메인 트리
(`/home/ubuntu/Workspace/nam-map`)에서 `uv run nam-map --root local …`으로 부른다.
사용자 동의가 필요한 일은 그렇다고 적었다. 백업은 늘 `local/archive/backup/<시각>_<이유>/`에 둔다.

## 1. 무엇이 무엇에 기대나

| 산출물(`local/` 아래) | 만드는 것 | 기대는 입력 | 낡았을 때 |
|---|---|---|---|
| 측정 결과 `results/<pid>.npz`·`.json` | `evaluate` | `.nam` 바이트(pid = sha256), 측정 코드(`store.ENGINE_VERSION`), 자극, 측정 IR(톤 82871), 파일의 `input_level_dbu` | 자동 감지: 엔진 버전·자극이 다르거나, 마지막 `evaluate`가 설정에 적은 IR 지문과 다르면 '측정 전'. IR 파일만 바꾸고 `evaluate`를 안 돌리면 감지 못 한다. 고치기는 수동 `evaluate` |
| 캐비넷 확인 기준 `calibration/gate0.json` | `gate0 calibrate`(사용자가 정한 뒤) | 조정용 절반 앰프 캡처의 결과, `--ir-dir` 아래 캐비넷 IR | 감지 없음 — 3절대로 |
| 기술 품질 기준 `calibration/qtech*.json` | `qtech calibrate`, 화면·`report`가 읽을 때 | 조정용 절반의 앰프 pass 캡처 구성, 캐비넷 확인 기준 | 구성·캐비넷 기준이 바뀌면 자동. 지표 계산이 바뀐 것은 감지 없음 → `qtech calibrate` |
| 결함 고정 세트 `defects/` | 처음 `defects run`, 다시 잴 때 `scripts/remeasure_defects.py` | `normal_set.json`의 고정 목록, 엔진 버전·자극 | 엔진·자극이 바뀌면 빠진 결과로 센다(`n_missing`). 측정 IR이 바뀐 것은 감지 없음(#47) |
| 태그 `state/tags.json` | `tags import`(사용자 동의) | 캡처 이름·회로 계보 | 라이브러리에서 빠진 캡처의 태그는 `stale`로 세고 지우지 않는다 |
| 아키타입·아키타입 특징·골든 `state/archetypes.json` | `archetype add`·`edit`·`signature`·`golden` | 사용자 동의 | 감지 없음. 아키타입 특징의 Metric 이름이 코드에서 사라지면 읽을 때 에러 |
| 재생 소리 `render/<key>.wav`·`.json` | 화면 재생, `serve`의 5분 주기, `prerender` | pid, DI 클립·기준 IR·합성 IR의 sha256, 렌더 코드(`render.RENDER_VERSION`) | 키가 달라져 자동으로 다시 만든다. 옛 파일은 지우지 않는다 |
| 설정 `state/config.json` | `set-reference-ir`·`set-di`·`evaluate` | 파일 경로와 sha256 | 쓸 때마다 sha256을 본다 — 파일 내용이 바뀌면 다시 `set-…`할 때까지 에러 |
| 이름 `t3k/neural-models-t3k/<tone>/tone.json`·`models.json` | `t3k download` | TONE3000 | 손으로 넣은 톤에는 없다 → 이름 없이 태그를 판정하지 않는다(스킬 6절) |
| 화면 서버 `nam-map-serve` | systemd 사용자 유닛 | 코드와 모듈 상수(엔진·렌더 버전, Metric 이름, 화면 문구) | 데이터는 요청마다 다시 읽는다 — 재시작 불필요. 코드가 바뀌면 재시작(7절) |

## 2. 캡처

### 더했다(`t3k download` 또는 손으로)
1. 수동: `evaluate local/t3k/neural-models-t3k`(`--ir-dir` 기본값 `local/t3k/irs-t3k`가 측정 IR 폴더다). 끝나기 전에는 화면에 '측정 전'이고 `captures`·`tags import`·`recommend`가 멈춘다.
2. 자동: 캐비넷 확인 판정(지금 기준). 수동(사람): 확인 필요 캡처를 `/gate0`에서 듣고 정한다.
3. 자동: 기술 품질 기준이 다음 화면 요청에서 다시 맞춰진다.
4. 자동: `serve`가 5분 안에 재생 소리를 만들기 시작한다(캡처 × 클립 수만큼 걸린다. 서버가 없으면 `prerender`).
5. 수동(에이전트 → 사용자 동의): `captures --untagged`로 태그를 판정해 `tags import --merge`(스킬 6절).
6. 선택(사용자가 정한 뒤): `gate0 calibrate` — 캐비넷 확인 기준은 새 캡처를 감지하지 않는다.
   - 채점 쪽 절반의 앰프 캡처나 풀 리그 캡처가 바뀌면 캐비넷 확인 채점 세트도 바뀌어 리포트에 '예비 채점 미실행'으로 나온다. `gate0 score`(한 번만)를 다시 할지는 사용자가 정한다. 기준을 다시 맞춘 뒤에는 전에 채점한 캡처와 겹치는 세트를 채점할 수 없다.
7. 문서: `CLAUDE.md` '로컬 실측 데이터'의 개수·메타데이터 집계를 새 날짜로 다시 센다.
- 손으로 넣을 때는 톤 폴더(`<tone_id>/`) 안에 둔다. 같은 톤은 그 폴더로 묶인다.

### 뺐다
1. 수동: 파일을 `local/archive/backup/<시각>_<이유>/removed/`로 옮긴다(지우지 않는다).
2. 자동: 다음 요청부터 목록·순위에서 빠진다. 결과·재생 소리·태그·골든·라벨·캐비넷 결정은 남아, 다시 넣으면 그대로 붙는다.
3. 수동: `--merge` 없이 태그를 통째로 넣을 때는 빠진 캡처의 태그를 먼저 덜어 낸다.
4. 결함 고정 세트(`local/defects/normal_set.json`)에 든 캡처면 `scripts/remeasure_defects.py`가 멈춘다 — 사용자에게 알린다.
5. 캐비넷 확인 채점 세트, 문서: 2절 '더했다'의 6·7과 같다.

## 3. 측정·기준

### 측정(feature·Metric·지표) 계산을 바꿨다 — 코드
1. 테스트 먼저. `store.ENGINE_VERSION`을 올린다. `tests/test_store.py`의 고정값 테스트는 자극·출력·변형 계산만 지킨다 — 입력 맞춤처럼 그 밖의 계산은 사람이 챙긴다.
2. 머지 → 서버 재시작(7절). 옛 서버는 새 결과를, 새 서버는 옛 결과를 '측정 전'으로 본다. 재측정 동안 순위가 비니 사용자에게 미리 알린다.
3. 수동: `local/results`·`local/defects`를 백업 → 전체 `evaluate`(12-09에 624개 64분) → `uv run python scripts/remeasure_defects.py`.
4. 백업과 값을 비교해 바뀐 범위가 의도와 같은지 본다. 다르면 멈추고 보고한다.
5. 바뀐 것에 따라:
   - 캐비넷 확인 지표·S2 출력: 사용자에게 `gate0 calibrate`가 필요하다고 알린다. 다시 조정하면 확인 필요 캡처를 사람이 다시 정한다.
   - 기술 품질 지표·라우드니스 이득: `qtech calibrate`.
   - Metric: 아키타입 특징 검정을 새 값으로 다시 한다(4절 아키타입 특징).
   - 입력 맞춤(`measure.input_delta_db`): 재생 소리도 바뀐다 → `render.RENDER_VERSION`도 올린다(5절).
6. 문서: 스킬 2-1절(Metric 뜻), README 두 파일(`README.md` 영문·`README.ko.md` 국문)의 측정·Metric 설명, `CLAUDE.md` '미검증 가정 1'(엔진 실측)이 맞는지 본다.

### 측정 IR(톤 82871 폴더)을 바꿨다
1. 수동: 전체 `evaluate`(기본 `--ir-dir`로). 결과에 적히는 IR 지문은 그 폴더 톤 82871 파일의 내용이라, 내용이 다른 폴더를 주면 그 뒤 모든 결과가 다시 낡는다.
2. 수동: `qtech calibrate`(라우드니스 이득이 IR로 정해진다). 사용자에게 `gate0 calibrate`가 필요하다고 알린다.
3. 수동: `local/defects/results`를 백업 폴더로 옮기고 `scripts/remeasure_defects.py`(결함 쪽은 IR 변화를 감지하지 않는다, #47).

## 4. 아키타입·아키타입 특징·태그

### 아키타입을 더했다
1. 수동(사용자 동의): `archetype add <이름> '<설명 — 기준 앰프: …>'`(스킬 1절). 화면 탭은 자동.
2. 수동(사용자 동의): `archetype signature`. 없으면 소리 점수 없이 등급·이름순이다.
3. 수동(에이전트 → 사용자 동의): `captures` 전체를 다시 훑어 새 아키타입 태그를 더한다(기존 태그와 함께 `--merge`).
- 코드는 바꾸지 않는다. 시드(`archetypes._SEED_SIGNATURES`)는 처음 여섯 개뿐이고, 스킬 1절 표도 그 여섯 개의 예시다. 새 아키타입의 근거는 `archetype list`의 설명이다.

### 아키타입 특징을 바꿨다
1. 근거: 새 기준 앰프 톤으로 검정한다. 판정 규칙은 계산 전에 `local/verify/`에 고정한다. 결과를 보여 주고 사용자 동의를 받는다.
2. 수동: `state/archetypes.json` 백업 → `archetype signature <이름> '<JSON 전체>'`(통째로 바뀐다). 자동: 다음 요청부터 순위에 반영된다.
3. 새 Metric 이름이 필요하면 먼저 코드: `ranking.descriptors` → `web.DESCRIPTOR_INFO`(같은 순서, 이름과 들어 보는 법) → 스킬 2-1절·README 두 파일의 Metric 표. 머지·재시작한 뒤에 2를 한다 — CLI가 이름을 검사하고, 옛 서버는 모르는 이름에서 에러를 낸다.
4. 시드 여섯 개의 아키타입 특징이면 `archetypes._SEED_SIGNATURES`와 그 고정값 테스트(`tests/test_archetypes.py`)도 같은 내용으로 맞춘다(새 저장소의 시작값).
5. 라벨은 일반어로 쓴다. 새 라벨은 같은 Metric·방향의 기존 라벨이 있으면 그중 하나를 그대로 쓴다.

### 태그를 바꿨다
1. 수동(사용자 동의): `state/tags.json` 백업 → `tags import <file> --merge`. 자동: 다음 요청부터 반영된다.
2. 태그·앰프 이름을 읽는 로컬 검정 도구(`local/tools/`)는 결과가 바뀔 수 있다 — 아키타입 특징 판단에 쓰고 있으면 다시 돌린다. `design_doc_fair_test.py`는 앰프 표(12-05 규칙)에 없는 2026-12-09 톤에서 멈춘다(KeyError). 고치려면 먼저 사용자와 정한다.

## 5. 재생

### 재생 소리 계산을 바꿨다 — 코드
1. 테스트 먼저. `render.RENDER_VERSION`을 올린다. 기본 경로의 출력이 바뀌면 `tests/test_render.py`의 고정값 테스트가 실패해 알려 준다 — 버전을 올리고 새 값을 적는다(피크 축소·추가 IR 경로는 묶이지 않으니 사람이 챙긴다).
2. 머지 → 서버 재시작. 자동: 키가 달라져 `serve`가 모두 다시 만든다(약 3,100개. 12-09에 1,135개가 47분 걸렸으니 2시간쯤). 그동안 처음 듣는 소리는 재생 전에 만드느라 늦다.
3. 옛 파일은 남는다(12-09에 12 GB). 지울지는 사용자에게 묻는다.

### DI 클립·기준 IR
- DI 클립을 더함(`local/di/*.wav`, 48 kHz mono): 자동 — 목록에 나오고 5분 안에 만들기 시작한다. 기본 클립을 바꾸려면 `set-di`.
- 기준 IR(`set-reference-ir`): 자동 — 모든 재생 소리를 다시 만든다(5절 위 2의 시간). 골든·캐비넷 결정에 적힌 IR sha256은 옛 값으로 남는다.

## 6. 문서

| 문서 | 담는 것 |
|---|---|
| `CLAUDE.md` | 사용자 결정, 실행 환경, 데이터 위치와 집계 |
| `.claude/skills/nam-map/SKILL.md` | 명령과 규칙(에이전트용). 2절 명령표는 테스트가 CLI와 맞춰 본다 |
| `/guide`(`web.py`의 `GUIDE_STEPS`·`GUIDE_TERMS`) | 사용자용 순서와 용어. 명령어를 쓰지 않는다(테스트) |
| `README.md`(영문, GitHub 기본)·`README.ko.md`(국문) | 프로젝트 소개(무엇·왜·어떻게), 화면 캡처, 순위 방법과 Metric 표(스킬 2-1절과 같은 내용), 아키타입 표(날짜 기준 수치), 설치·모델 넣기(접힌 절). 두 파일은 같은 구성이라 함께 고친다 |
| `docs/nam_a2_darkglass_anagram.md` | 초도 설계서 v0.2.1 원문. 고치지 않는다 |
| 이 문서 | 바뀐 뒤 할 일 |

- 바꾼 동작이 위 문서 중 어디에 적혀 있는지 찾아 같은 PR에서 고친다.
- 버전 상수(`*_VERSION`)를 새로 만들면 이 문서에 그 이름과 올린 뒤의 순서를 적는다(`tests/test_repo_guarantees.py`가 이름이 여기 있는지 본다).

## 7. 코드를 main에 머지했다
1. 메인 트리가 머지 커밋을 받았는지 본다: `git merge-base --is-ancestor <머지 커밋> HEAD`.
2. `uv sync` → `systemctl --user restart nam-map-serve`.
3. 확인은 소리가 아닌 페이지 GET(`/guide`·`/archetypes`)으로 한다. 재생 주소는 부르지 않는다(재생 기록이 남는다).
4. 버전을 올린 PR이면 3·5절의 해당 순서를 이어서 한다.
