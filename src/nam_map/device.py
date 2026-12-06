"""Anagram에 TONE3000 톤 넣기 — Darkglass Suite 없이 WSL(Linux)에서.

Suite(6.10.0 설치 번들)가 TONE3000 탭에서 톤을 페달에 보낼 때와 같은 순서다:
1. HID로 페달의 TONE3000 톤 목록을 읽어 그 톤이 이미 있는지 본다 — 있으면 보내지 않는다.
2. 없으면 톤 폴더의 `.nam`을 루트에 담은 `<tone_id>.zip`의 정보와 TONE3000 톤 객체(`t3k_tone`)를
   `open_file_receiver`로 알린다.
3. 같은 기기의 USB 시리얼(CDC ACM)로 libfios 순서에 맞춰 zip을 보낸다 — 13바이트 명령
   `s 0x<크기>` → (`w 0x<n>` + 최대 0x2000바이트 → 기기 `ok`) 반복 → `q`.
페달은 모델을 `neural-models-t3k/<tone_id>/<model_id>.nam`에 둔다 — TONE3000 NAM Loader 블록이
모델을 가리키는 자리다(Suite 블록 화면이 이 경로를 `/`로 잘라 톤 번호를 읽는다).
WSL에 페달이 안 보이면 Windows의 usbipd-win을 WSL에서 불러 붙인다(`attach`).

HID 프레이밍은 anagram-tone-maker(basster6, MIT) `tools/anagram.py`의 `call()`과 바이트까지 같다
— 기기에서 확인된 유일한 기준이다. 그 저장소는 import하지 않는다(CLAUDE.md).
"""

import io
import json
import os
import re
import select
import subprocess
import sys
import termios
import time
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

VENDOR_ID, PRODUCT_ID = 0x2FA6, 0x2500
REPORT, TAG, START, END = 64, 0x01, b"DSTART", b"DEND"
CMD_SIZE, CHUNK = 13, 0x2000  # libfios.h CMD_SIZE·MAX_PAYLOAD_SIZE
DIR_NAME = "neural-models-t3k"
DEVICE_DIR = f"/data/user-files/{DIR_NAME}"
INCOMPLETE_MARKER = ".upload-incomplete"  # 톤 폴더에 두는 표시 파일(`.nam`이 아니라 보내지 않는다)
# Suite는 이 펌웨어부터 `open_file_receiver`를 보호 없이(다른 HID 동작과 같이) 보낸다
MIN_FIRMWARE = (1, 13)
LOOKUP = "get_t3k_tones_metadata_by_ids"  # 페달의 TONE3000 톤 목록(Suite TONE3000 탭)
T3K_CAPABILITY = "t3k-v2"  # Suite는 기기 능력에 이것이 있어야 LOOKUP을 쓴다
HID_TIMEOUT_S = 20.0  # anagram-tone-maker 기본값
LOOKUP_TIMEOUT_S = 30.0  # Suite의 get_t3k_tones_metadata_by_ids 대기
RECEIVER_TIMEOUT_S = 15.0  # Suite의 open_file_receiver 대기
ACK_TIMEOUT_S = 30.0  # libfios는 무한정 기다린다
# 마지막 ok 뒤 페달이 zip을 풀어 목록에 올리기까지(모른다 — 넉넉히).
# 늦은 답(LOOKUP_TIMEOUT_S) 뒤에도 한 번 더 물을 수 있게 그 두 배 이상
LIST_WAIT_S = 60.0
# Python termios에 없는 Linux 값(asm-generic/termbits.h)
IUTF8, EXTPROC = 0o040000, 0o200000
# shortcut: usbipd-win을 winget 기본 위치에서만 찾는다 — 다른 곳에 깔았으면 이 두 값을 고친다
USBIPD = Path("/mnt/c/Program Files/usbipd-win/usbipd.exe")
USBIPD_WIN = r"C:\Program Files\usbipd-win\usbipd.exe"
PEDAL_INSTANCE = f"USB\\VID_{VENDOR_ID:04X}&PID_{PRODUCT_ID:04X}\\"
ATTACH_WAIT_S = 15.0  # usbipd attach 뒤 커널이 노드를 만들기까지(모른다 — 넉넉히)

NOT_FOUND = (
    f"Anagram이 WSL에 안 보인다(USB {VENDOR_ID:04x}:{PRODUCT_ID:04x}). "
    "드라이버가 안 올라왔으면 `sudo modprobe -a usbhid hid_generic cdc_acm` 뒤 다시 한다"
)


class AnagramError(OSError):
    """페달이 거절했거나 예상과 다르게 답했다."""


# ---- 저수준 입출력 ----


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def read_exact(fd: int, n: int, timeout: float) -> bytes:
    buf = b""
    deadline = time.monotonic() + timeout
    while len(buf) < n:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            raise TimeoutError(f"{timeout:g}초 안에 {n}바이트 중 {len(buf)}바이트만 왔다: {buf!r}")
        chunk = os.read(fd, n - len(buf))
        if not chunk:
            raise AnagramError(f"연결이 끊겼다({n}바이트 중 {len(buf)}바이트 받음): {buf!r}")
        buf += chunk
    return buf


# ---- HID ----


def hid_reports(action: str, payload: dict) -> list[bytes]:
    """0x01 태그 + 63바이트씩, 0으로 채운다. 끝에 채움만 있는 보고서를 하나 더 보낸다."""
    # 비ASCII는 \uXXXX로 간다(Suite는 UTF-8 그대로) — 같은 JSON이지만 기기 미확인
    frame = START + json.dumps({"action": action, "payload": payload}).encode() + END
    step = REPORT - 1
    n = (len(frame) + step - 1) // step + 1
    return [bytes([TAG]) + frame[i * step : (i + 1) * step].ljust(step, b"\0") for i in range(n)]


def parse_reply(text: bytes) -> dict | None:
    """태그·채움을 뺀 바이트에서 답의 payload. 아직 덜 왔으면 None."""
    start, stop = text.find(START), text.rfind(END)
    if start == -1 or stop <= start:
        return None
    try:
        reply = json.loads(text[start + len(START) : stop])
    except json.JSONDecodeError as e:
        raise AnagramError(f"페달 답이 JSON이 아니다({e}): {text!r}") from e
    payload = reply.get("payload", {}) if isinstance(reply, dict) else None
    if not isinstance(payload, dict):
        raise AnagramError(f"페달 답의 payload가 객체가 아니다: {text!r}")
    return payload


def _read_report(fd: int) -> bytes:
    if not (report := os.read(fd, REPORT)):
        raise AnagramError("페달 HID 연결이 끊겼다")
    return report


def hid_call(fd: int, action: str, payload: dict, timeout: float) -> dict:
    while select.select([fd], [], [], 0.001)[0]:  # 지난 교환에서 남은 답을 버린다
        _read_report(fd)
    for report in hid_reports(action, payload):
        write_all(fd, report)
        time.sleep(0.01)
    acc = bytearray()
    deadline = time.monotonic() + timeout
    while (left := deadline - time.monotonic()) > 0:
        if select.select([fd], [], [], min(left, 0.2))[0]:
            acc.extend(b for b in _read_report(fd) if b not in (0x00, TAG))
            if (reply := parse_reply(bytes(acc))) is not None:
                return reply
    raise TimeoutError(
        f'페달이 "{action}"에 {timeout:g}초 안에 답하지 않았다. 받은 것: {bytes(acc)!r}'
    )


# ---- 시리얼(libfios) ----


def open_serial(path: str | Path) -> int:
    """libfios `fios_serial_open`(Linux)과 같은 termios 설정."""
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        iflag, oflag, cflag, lflag, _, _, cc = termios.tcgetattr(fd)
        iflag &= ~(
            termios.IGNBRK | termios.BRKINT | termios.PARMRK | termios.INPCK | termios.ISTRIP
            | termios.INLCR | termios.IGNCR | termios.ICRNL | termios.IUCLC | termios.IXON
            | termios.IXANY | termios.IXOFF | termios.IMAXBEL | IUTF8
        )  # fmt: skip
        iflag |= termios.IGNPAR
        oflag &= ~(
            termios.OPOST | termios.OLCUC | termios.ONLCR | termios.OCRNL | termios.ONLRET
            | termios.OFILL
        )  # fmt: skip
        oflag |= termios.ONOCR
        lflag &= ~(
            termios.ISIG | termios.ICANON | termios.ECHO | termios.ECHOE | termios.ECHOK
            | termios.ECHONL | termios.TOSTOP | termios.ECHOCTL | termios.ECHOPRT | termios.ECHOKE
            | termios.IEXTEN | EXTPROC
        )  # fmt: skip
        cflag &= ~(
            termios.CSIZE | termios.CSTOPB | termios.CRTSCTS | termios.PARENB | termios.PARODD
            | termios.HUPCL
        )  # fmt: skip
        cflag |= termios.CS8
        cc[termios.VTIME], cc[termios.VMIN] = 0, 1
        speed = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, [iflag, oflag, cflag, lflag, speed, speed, cc])
        termios.tcflush(fd, termios.TCIOFLUSH)
        os.set_blocking(fd, True)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _cmd(text: str) -> bytes:
    return text.encode().ljust(CMD_SIZE, b"\0")


def send_file(fd: int, data: bytes, timeout: float) -> None:
    write_all(fd, _cmd(f"s 0x{len(data):08x}"))
    for i in range(0, len(data), CHUNK):
        piece = data[i : i + CHUNK]
        write_all(fd, _cmd(f"w 0x{len(piece):08x}") + piece)
        if (ack := read_exact(fd, CMD_SIZE, timeout)) != _cmd("ok"):
            raise AnagramError(f"페달이 {i}바이트 뒤 덩어리에 ok 대신 답했다: {ack!r}")
    write_all(fd, _cmd("q"))


# ---- 톤 하나 ----


def library_ids(file: str) -> tuple[int, int]:
    """`capture`의 `file`(라이브러리 안 `<tone_id>/<model_id>.nam`)에서 TONE3000 톤·모델 번호."""
    if (m := re.fullmatch(r"(\d+)/(\d+)\.nam", file)) is None:
        raise ValueError(f"TONE3000 라이브러리 경로(<tone_id>/<model_id>.nam)가 아니다: {file}")
    return int(m[1]), int(m[2])


def _check_firmware(reply: dict) -> None:
    try:
        version = str(reply["data"]["version"])
        capabilities = reply["data"].get("capabilities")
    except (KeyError, TypeError, AttributeError) as e:
        raise AnagramError(f"펌웨어 버전 답 모양이 다르다: {reply!r}") from e
    if (m := re.match(r"v?(\d+)\.(\d+)", version.strip())) is None:
        raise AnagramError(f"펌웨어 버전을 읽지 못했다: {version!r}")
    if (int(m[1]), int(m[2])) < MIN_FIRMWARE:
        raise AnagramError(f"펌웨어 {version}: 파일 넣기는 1.13 이상에서만 한다")
    if not isinstance(capabilities, list) or T3K_CAPABILITY not in capabilities:
        raise AnagramError(
            f"펌웨어 {version}에 TONE3000 톤 넣기({T3K_CAPABILITY})가 없다(기기 능력: "
            f"{capabilities!r}) — 펌웨어를 올린다"
        )


def _is_tone(t: object) -> bool:
    return (
        isinstance(t, dict)
        and type(t.get("t3k_tone_id")) is int
        and isinstance(models := t.get("models"), list)
        and all(isinstance(m, dict) and type(m.get("t3k_model_id")) is int for m in models)
    )


def pedal_models(hid_fd: int, tone_id: int) -> set[int] | None:
    """페달에 있는 그 톤의 TONE3000 모델 번호들. 톤이 없으면 None.

    Suite TONE3000 탭이 이 답을 읽는 모양(`success`, `data[].t3k_tone_id`,
    `data[].models[].t3k_model_id`)이 아니거나 묻지 않은 톤이 섞이면(거르지 않고 자른 목록일 수
    있다) 멈춘다 — '없음'으로 잘못 읽으면 페달의 톤을 덮어쓴다.
    """
    reply = hid_call(hid_fd, LOOKUP, {"t3k_ids": [tone_id]}, LOOKUP_TIMEOUT_S)
    tones = reply.get("data")
    if not (
        reply.get("success")
        and isinstance(tones, list)
        and all(_is_tone(t) and t["t3k_tone_id"] == tone_id for t in tones)
    ):
        raise AnagramError(f"페달의 TONE3000 톤 목록을 읽지 못했다: {reply!r}")
    return {m["t3k_model_id"] for t in tones for m in t["models"]} if tones else None


def _local_models(tone_dir: Path, model_id: int) -> dict[int, Path]:
    """톤 폴더의 `.nam` {모델 번호: 파일}, 이름순. 넣을 모델이 없으면 멈춘다(빼고 보내게 된다)."""
    paths = sorted(tone_dir.glob("*.nam"))
    if odd := [p.name for p in paths if not p.stem.isdigit()]:
        raise ValueError(f"{tone_dir}에 TONE3000 모델 번호가 아닌 파일이 있다: {odd}")
    if model_id not in (local := {int(p.stem): p for p in paths}):
        raise FileNotFoundError(f"{tone_dir}에 {model_id}.nam이 없다")
    return local


def _tone_zip(local: dict[int, Path], tone: dict) -> tuple[bytes, dict]:
    """(로컬 모델을 루트에 담은 zip, 그 모델만 `a2_models`에 남긴 톤 객체).

    Suite는 톤 폴더 전체를 보낸다. 라이브러리에서 뺀 모델은 보내지 않고 목록에서도 뺀다
    (사용자 결정 2026-12-05 — 일부만 보내도 페달이 받는지는 기기 미확인).
    """
    if unlisted := sorted(local.keys() - {m["id"] for m in tone["a2_models"]}):
        raise ValueError(
            f"TONE3000 톤 {tone['id']}의 A2 모델 목록에 없는 로컬 모델: {unlisted} "
            "— 페달에 보낼 톤 정보를 만들 수 없다"
        )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in local.values():  # Suite처럼 폴더 없이
            z.write(p, p.name)
    models = [m for m in tone["a2_models"] if m["id"] in local]
    # `a2_models_count` 같은 톤 전체 개수는 TONE3000 값 그대로 — 페달이 쓰는지 몰라 고치지 않는다
    return buf.getvalue(), {**tone, "a2_models": models}


def put_tone(
    hid_fd: int,
    serial_path: str | Path,
    tone_dir: Path,
    model_id: int,
    tone_info: Callable[[int], dict],
) -> tuple[str, bool]:
    """톤 폴더를 페달의 `neural-models-t3k/<tone_id>/`에 넣는다.

    (모델의 페달 쪽 경로, 이번에 넣었는지)를 준다. `tone_info(tone_id)`는 TONE3000 톤 객체
    (`a2_models` 포함)다 — 페달에 없는 톤을 보낼 때만 부른다.
    """
    tone_id = int(tone_dir.name)
    device_path = f"{DEVICE_DIR}/{tone_id}/{model_id}.nam"
    # 톤 정보는 받을 준비를 시킬 때 넘어간다 — 그 뒤로 멈추면 반쯤 든 톤이 '이미 있음'으로 보인다
    recover = (
        f"페달을 껐다 켜고, Darkglass Suite TONE3000 탭에 톤 {tone_id}이 보이면 페달에서 뺀 뒤 "
        "다시 실행한다"
    )
    marker = tone_dir / INCOMPLETE_MARKER  # 전송을 시작하고 확인을 못 끝냈다는 표시
    local = _local_models(tone_dir, model_id)
    _check_firmware(hid_call(hid_fd, "fetch_firmware_version", {}, HID_TIMEOUT_S))
    try:
        there = pedal_models(hid_fd, tone_id)
    except AnagramError as e:
        raise AnagramError(f"{e} — 아무것도 보내지 않았다") from e
    if there is not None:
        if marker.exists():
            raise AnagramError(
                f"톤 {tone_id}은 페달 목록에 있지만 지난번 전송이 끝까지 갔는지 확인되지 않았다"
                f"(모델 파일이 없을 수 있다). {recover}"
            )
        if model_id not in there:
            raise AnagramError(
                f"페달에 톤 {tone_id}은 있는데 모델 {model_id}이 없다 — 톤 단위로만 넣는다. "
                "Darkglass Suite TONE3000 탭에서 이 톤을 페달에서 뺀 뒤 다시 실행한다"
            )
        return device_path, False
    data, t3k_tone = _tone_zip(local, tone_info(tone_id))
    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    # Suite가 TONE3000 톤을 보낼 때의 값 그대로 — filePath는 Suite가 zip을 두는 자리(톤 폴더 옆)이고
    # 페달은 이 경로를 읽지 못한다. 기기가 각 값을 어떻게 쓰는지는 모른다
    info = {
        "filePath": f"{tone_dir}.zip",
        "fileName": f"{tone_id}.zip",
        "name": f"{tone_id}.zip",
        "isT3k": True,
        "dirName": DIR_NAME,
        "t3k_tone": t3k_tone,
        "timestamp": now,
        "isFirmware": False,
    }
    marker.write_text(now, encoding="utf-8")
    try:
        reply = hid_call(hid_fd, "open_file_receiver", info, RECEIVER_TIMEOUT_S)
        if reply.get("success") != 1:
            marker.unlink()  # 거부된 announce는 톤을 올리지 않았다 — 답이 없던 경우와 다르다
            raise AnagramError(f"페달이 받을 준비를 못 했다(open_file_receiver): {reply!r}")
        fd = open_serial(serial_path)
        try:
            send_file(fd, data, ACK_TIMEOUT_S)
        finally:
            os.close(fd)
    except (OSError, termios.error) as e:  # termios.error는 OSError가 아니다
        raise AnagramError(f"톤 {tone_id}을 넣지 못했다({e}). {recover}") from e
    deadline = time.monotonic() + LIST_WAIT_S
    # libfios 수신기는 덩어리마다 ok를 먼저 보내고 쓴다 — 목록에 오를 때까지 다시 읽는다
    while True:
        try:
            if model_id in (pedal_models(hid_fd, tone_id) or set()):
                marker.unlink()
                return device_path, True
        except TimeoutError:
            pass  # 톤을 푸느라 답이 늦다 — 마감까지 다시 묻는다
        except OSError as e:
            msg = f"톤 {tone_id}을 모두 보낸 뒤 확인하지 못했다({e}). {recover}"
            raise AnagramError(msg) from e
        if time.monotonic() >= deadline:
            raise AnagramError(
                f"톤 {tone_id}: 페달이 모두 받았다고 답했지만 {LIST_WAIT_S:g}초 안에 목록에 "
                f"나오지 않았다. {recover}"
            )
        time.sleep(0.5)


# ---- 기기 찾기(sysfs) ----


def _usage_page(desc: bytes) -> int | None:
    match list(desc[:3]):  # bytes는 시퀀스 패턴에 맞지 않는다
        case [0x06, lo, hi]:
            return lo | hi << 8
        case [0x05, page, *_]:
            return page
    return None


def find_hidraw(sys_root: Path, dev_root: Path) -> Path:
    """Anagram의 hidraw 노드. 여러 개면 제조사 정의(0xFF00) 인터페이스를 고른다."""
    want = f"{VENDOR_ID:08X}:{PRODUCT_ID:08X}"
    found = [
        p
        for p in sorted((sys_root / "class" / "hidraw").glob("hidraw*"))
        if f"HID_ID=0003:{want}" in (p / "device" / "uevent").read_text(encoding="utf-8")
    ]
    vendor = [
        p
        for p in found
        if _usage_page((p / "device" / "report_descriptor").read_bytes()) in (0xFF, 0xFF00)
    ]
    if not (vendor or found):
        raise AnagramError(NOT_FOUND)
    return dev_root / (vendor or found)[0].name


def find_serial(sys_root: Path, dev_root: Path) -> Path:
    """Anagram의 CDC ACM 포트. USB 장치 폴더(인터페이스의 부모)의 idVendor·idProduct로 고른다."""
    for p in sorted((sys_root / "class" / "tty").glob("ttyACM*")):
        usb = (p / "device").resolve().parent
        ids = [usb / "idVendor", usb / "idProduct"]
        if all(f.exists() for f in ids) and [
            int(f.read_text(encoding="utf-8"), 16) for f in ids
        ] == [VENDOR_ID, PRODUCT_ID]:
            return dev_root / p.name
    raise AnagramError(NOT_FOUND)


# ---- WSL에 붙이기(usbipd-win을 WSL에서 부른다) ----


def _usbipd(*args: str) -> str:
    try:
        r = subprocess.run(
            [USBIPD, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as e:
        raise AnagramError(
            f"{USBIPD}가 없다 — Windows에 usbipd-win을 설치한다(`winget install usbipd`)"
        ) from e
    if r.returncode:
        raise AnagramError(f"usbipd {args[0]} 실패: {(r.stdout + r.stderr).strip()}")
    return r.stdout  # state의 JSON — stderr 경고가 섞이지 않게 따로 읽는다


def _windows_pedal() -> dict:
    """`usbipd state`에서 Windows에 꽂힌 Anagram 항목."""
    out = _usbipd("state")
    try:
        found = [
            d
            for d in json.loads(out)["Devices"]
            if d["InstanceId"].upper().startswith(PEDAL_INSTANCE) and d["BusId"]
        ]
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise AnagramError(f"usbipd state 출력을 읽지 못했다({e!r}): {out[:200]!r}") from e
    if not found:
        raise AnagramError(
            f"Windows에 Anagram(USB {VENDOR_ID:04x}:{PRODUCT_ID:04x})이 안 보인다 "
            "— USB 케이블과 페달 전원을 확인한다"
        )
    return found[0]


def attach(sys_root: Path, dev_root: Path) -> tuple[Path, Path]:
    """페달을 Windows에서 WSL로 넘기고 (hidraw, ttyACM) 노드를 준다.

    공유 등록(bind)은 Windows 관리자 권한이 들어, 처음 한 번 확인 창을 띄운다. 등록은 남는다.
    """
    pedal = _windows_pedal()
    if pedal["PersistedGuid"] is None:
        print(
            "Windows 관리자 확인 창이 뜬다 "
            "— '예'를 누르면 페달을 WSL과 공유하도록 등록한다(처음 한 번).",
            file=sys.stderr,
        )
        bind = (
            f"Start-Process -FilePath '{USBIPD_WIN}' -ArgumentList 'bind','--busid',"
            f"'{pedal['BusId']}' -Verb RunAs -Wait -WindowStyle Hidden"
        )
        # 관리자 프로세스의 종료 코드는 WSL로 오지 않는다 — 결과는 state로 다시 본다
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", bind], capture_output=True, check=False
        )
        pedal = _windows_pedal()
        if pedal["PersistedGuid"] is None:
            raise AnagramError(
                "페달을 WSL과 공유하도록 등록하지 못했다 "
                "— Windows 관리자 확인 창에서 '예'를 눌러야 한다(처음 한 번)"
            )
    if pedal["ClientIPAddress"] is None:
        try:
            _usbipd("attach", "--wsl", "--busid", pedal["BusId"])
        except AnagramError as e:
            raise AnagramError(
                f"{e}\nDarkglass Suite가 페달을 잡고 있으면 끄고 다시 한다: "
                'taskkill.exe /F /IM "Darkglass Suite.exe"'
            ) from e
    deadline = time.monotonic() + ATTACH_WAIT_S
    while True:
        try:
            find_hidraw(sys_root, dev_root), find_serial(sys_root, dev_root)
            break
        except AnagramError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.5)
    # udev가 남은 인터페이스를 올리고 노드 권한(udev 규칙·dialout)을 걸 때까지 기다린 뒤 다시 찾는다
    # — 먼저 고르면 제조사 인터페이스가 아닌 hidraw를 잡거나 권한 오류로 보인다
    subprocess.run(["udevadm", "settle", "--timeout=10"], check=False)
    return find_hidraw(sys_root, dev_root), find_serial(sys_root, dev_root)


def upload(
    library: Path,
    file: str,
    tone_info: Callable[[int], dict],
    sys_root: Path = Path("/sys"),
    dev_root: Path = Path("/dev"),
) -> tuple[str, bool]:
    """라이브러리의 `file`(`<tone_id>/<model_id>.nam`)이 든 톤을 페달에 넣는다(`put_tone`)."""
    _, model_id = library_ids(file)  # 페달을 붙이기(관리자 확인 창) 전에 본다
    try:
        hid_path, serial_path = find_hidraw(sys_root, dev_root), find_serial(sys_root, dev_root)
    except AnagramError:  # 아직 Windows 쪽에 있다
        hid_path, serial_path = attach(sys_root, dev_root)
    # 받을 준비를 시킨 뒤에 시리얼이 안 열리면 페달이 기다린 채 남는다 — 먼저 본다
    if not os.access(serial_path, os.R_OK | os.W_OK):
        raise AnagramError(f"{serial_path}를 열 권한이 없다 — `sudo usermod -aG dialout $USER`")
    try:
        hid_fd = os.open(hid_path, os.O_RDWR)
    except PermissionError as e:
        raise AnagramError(
            f"{hid_path}를 열 권한이 없다 — README의 udev 규칙을 넣고 페달을 다시 붙인다"
        ) from e
    try:
        return put_tone(hid_fd, serial_path, (library / file).parent, model_id, tone_info)
    finally:
        os.close(hid_fd)
