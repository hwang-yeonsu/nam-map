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

`uv run nam-map upload <profile_id>`는 `capture`가 넘기는 캡처 파일을 페달의 `neural-models`에 넣는다. Darkglass Suite가 쓰는 순서(HID `open_file_receiver` → USB 시리얼 전송)를 따랐고, 페달에서는 아직 돌려 보지 않았다(미검증). 첫 실행은 버려도 되는 캡처로 한다.

- 출력 `device_path`는 페달이 붙인 이름이다(`/data/user-files/neural-models/C56.nam` 꼴). 프리셋은 이 경로를 가리킨다(Neural Amp·Pedal 블록이 A2 캡처를 여기서 읽는지는 첫 실행에서 확인).
- 같은 원래 파일 이름·크기가 페달에 이미 있으면 다시 넣지 않고 그 경로를 준다(`uploaded: false`). 이름만 같고 크기가 다르면 거절한다.
- 전송이 중간에 멈추면 페달을 껐다 켜고, 반쯤 받은 항목이 남았으면 페달에서 지운 뒤 다시 한다.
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
