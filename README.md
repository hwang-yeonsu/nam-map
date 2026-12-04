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
1. Windows 관리자 PowerShell: `winget install usbipd` → `usbipd list`에서 Anagram(`2fa6:2500`)의 BUSID 확인 → `usbipd bind --busid <BUSID>`
2. WSL: hidraw 권한(udev 규칙). 시리얼(`/dev/ttyACM*`)은 `dialout` 그룹이면 된다(`id`로 확인).
   ```
   echo 'KERNEL=="hidraw*", ATTRS{idVendor}=="2fa6", ATTRS{idProduct}=="2500", MODE="0660", GROUP="plugdev"' | sudo tee /etc/udev/rules.d/70-anagram.rules
   sudo udevadm control --reload-rules
   ```

넣을 때마다:
1. Darkglass Suite를 끈다(트레이까지). 페달을 붙잡고 있으면 HID가 열리지 않는다.
2. Windows: `usbipd attach --wsl --busid <BUSID>`. 붙어 있는 동안 Windows(Suite)에서는 페달이 보이지 않는다. 뗄 때는 `usbipd detach --busid <BUSID>`.
3. WSL: `ls /dev/hidraw* /dev/ttyACM*`로 노드를 확인하고(없으면 `sudo modprobe -a usbhid hid_generic cdc_acm`) `uv run nam-map upload <profile_id>`.
