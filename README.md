# nam-map

NAM A2 앰프 프로파일(`.nam`)의 품질을 재고, 목표 톤(아키타입)에 가까운 프로파일을 추천하는 로컬 도구다.

## 시작

```
uv sync
uv run nam-map evaluate <프로파일 폴더>
uv run nam-map gate0 calibrate
uv run nam-map qtech calibrate
uv run nam-map set-reference-ir <캐비넷 IR wav>
uv run nam-map set-di <DI 클립 wav>
uv run nam-map serve
```

`serve` 뒤 http://127.0.0.1:8766/guide 를 연다. 누가 무엇을 어느 순서로 하는지와 용어는 그 화면에 있다.

- 명령 목록: `uv run nam-map --help`
- 모델·IR·모델별 결과는 `local/`에만 둔다(커밋하지 않는다).

## Anagram에 모델 넣기(WSL)

`uv run nam-map upload <profile_id>`는 `capture`가 넘기는 캡처의 TONE3000 톤을 페달의 TONE3000 자리에 넣는다. 기기의 TONE3000 NAM Loader 블록이 모델을 읽는 곳이다. Darkglass Suite 6.10.0이 TONE3000 탭에서 톤을 보내는 순서(HID로 페달의 톤 목록 확인 → `open_file_receiver` → USB 시리얼로 `<tone_id>.zip` 전송 → 목록 재확인)를 따랐고, 페달에서는 아직 돌려 보지 않았다(미검증). 톤 전체를 보내므로(큰 톤은 20 MB가 넘는다) 첫 전송은 페달에 없는 작은 톤으로 한다. Suite로 이미 넣은 톤의 캡처는 아무것도 보내지 않고 경로만 받으니, 그것으로 먼저 해 보면 페달 목록 읽기를 확인할 수 있다.

- 출력 `device_path`는 `/data/user-files/neural-models-t3k/<tone_id>/<model_id>.nam`이다. 프리셋의 TONE3000 NAM Loader 블록은 이 경로를 가리킨다.
- 톤 단위로 넣는다. 페달에 그 톤이 이미 있으면(Suite로 넣은 톤 포함) 보내지 않고 경로를 준다(`uploaded: false`). 톤은 있는데 그 모델이 없으면 거절한다 — Suite TONE3000 탭에서 그 톤을 페달에서 뺀(Unsync) 뒤 다시 한다.
- 페달에 없는 톤은 TONE3000 API에서 톤 정보(A2 모델 목록)를 받아 함께 보낸다. 환경 변수 `T3K_CLIENT_ID`와 `t3k login` 토큰이 필요하다. 라이브러리에서 뺀 모델은 보내지 않고 목록에서도 뺀다.
- 펌웨어 1.13 이상, 기기 능력 `t3k-v2`가 있어야 한다.
- 보내는 중이나 보낸 뒤 확인에서 멈추면 페달을 껐다 켜고, Suite TONE3000 탭에 그 톤이 보이면 뺀 뒤 다시 한다(톤 정보는 전송 전에 넘어가 반쯤 든 톤이 '이미 있음'으로 보일 수 있다).
- anagram-tone-maker(MCP 포함)와 동시에 쓰지 않는다 — 같은 HID 노드를 쓴다.

처음 한 번:
1. Windows: `winget install usbipd`(usbipd-win). Windows에서 직접 할 일은 이것뿐이다.
2. WSL: hidraw 권한(udev 규칙). 시리얼(`/dev/ttyACM*`)은 `dialout` 그룹이면 된다(`id`로 확인).
   ```
   echo 'KERNEL=="hidraw*", ATTRS{idVendor}=="2fa6", ATTRS{idProduct}=="2500", MODE="0660", GROUP="plugdev"' | sudo tee /etc/udev/rules.d/70-anagram.rules
   sudo udevadm control --reload-rules
   ```

넣을 때마다: 페달을 USB로 꽂고 WSL에서 `uv run nam-map upload <profile_id>`.
- WSL에 페달이 안 보이면 `upload`가 WSL에서 usbipd-win을 불러 붙인다(`usbipd attach --wsl`). 붙어 있는 동안 Windows(Suite)에서는 페달이 보이지 않는다. 끝난 뒤에도 붙여 둔다(anagram-tone-maker도 WSL에서 쓴다).
- 처음 붙일 때 Windows 관리자 확인 창이 한 번 뜬다. '예'를 누르면 페달을 공유 등록(`usbipd bind`)하고, 등록은 재부팅해도 남는다(다른 USB 포트에 꽂으면 다시 뜰 수 있다 — 미확인).
- Darkglass Suite가 페달을 잡고 있으면 붙이기가 실패한다(`Device busy`). WSL에서 `taskkill.exe /F /IM "Darkglass Suite.exe"`로 끄고 다시 한다.
- 붙였는데 노드가 안 생기면 `sudo modprobe -a usbhid hid_generic cdc_acm`.
- Windows로 돌려줄 때(WSL에서): `"/mnt/c/Program Files/usbipd-win/usbipd.exe" detach --hardware-id 2fa6:2500`. 페달 USB를 뺐다 꽂아도 돌아간다.
