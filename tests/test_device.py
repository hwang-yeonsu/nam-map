"""Anagram에 NAM 파일 넣기(`device`). 페달 대신 같은 의미로 움직이는 가짜를 쓴다.

- HID: SOCK_SEQPACKET 소켓 쌍 — hidraw처럼 쓰기 한 번이 보고서 하나다.
- 시리얼: 의사 터미널(pty) — 실제 tty라 termios 설정이 그대로 걸린다.
- 받는 쪽: libfios `_fios_receive_thread`(Suite 번들에 든 C 소스)의 순서를 따른다.
- 페달 파일 목록: Suite 번들 모의 목록의 항목 모양(`file_name`·`original_file_name`).
"""

import json
import math
import os
import select
import socket
import sys
import threading
from datetime import datetime
from pathlib import Path
from unittest import mock

import pytest

from nam_map import device

# libfios.h — 명령은 13바이트(`w ` + `0xffffffff` + NUL), 덩어리는 최대 0x2000바이트
FIOS_CMD = 13
FIOS_MAX_PAYLOAD = 0x2000
REPORT = 64


def _cmd(text: str) -> bytes:
    return text.encode().ljust(FIOS_CMD, b"\0")


def _read(fd: int, n: int, timeout: float = 5.0) -> bytes:
    buf = b""
    while len(buf) < n:
        if not select.select([fd], [], [], timeout)[0]:
            raise TimeoutError(f"{n}바이트 중 {len(buf)}")
        buf += os.read(fd, n - len(buf))
    return buf


# ---- 가짜 페달: HID ----


def _frame_reports(obj: dict) -> list[bytes]:
    """기기 답장: 0x01 태그 + 63바이트씩, 0으로 채운다."""
    frame = b"DSTART" + json.dumps(obj).encode() + b"DEND"
    return [b"\x01" + frame[i : i + 63].ljust(63, b"\0") for i in range(0, len(frame), 63)]


class FakeHid:
    """요청 프레임을 다 받으면 handlers[action](payload)로 답한다. 모르는 동작은 답하지 않는다."""

    def __init__(self, handlers: dict):
        self.handlers = handlers
        self.requests: list[dict] = []
        self.host, self.dev = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        acc = b""
        while True:
            try:
                report = self.dev.recv(REPORT)
            except OSError:
                return
            if not report:
                return
            acc += bytes(b for b in report if b not in (0x00, 0x01))
            if b"DEND" not in acc:
                continue
            req = json.loads(acc[acc.index(b"DSTART") + 6 : acc.index(b"DEND")])
            acc = b""
            self.requests.append(req)
            if (handler := self.handlers.get(req["action"])) is not None:
                for r in _frame_reports({"action": req["action"], "payload": handler(req)}):
                    self.dev.send(r)

    def close(self) -> None:
        self.host.close()
        self.dev.close()


@pytest.fixture
def hid_factory():
    made = []

    def make(handlers):
        made.append(FakeHid(handlers))
        return made[-1]

    yield make
    for h in made:
        h.close()


# ---- 가짜 페달: 시리얼 ----


@pytest.fixture
def pty():
    """(master fd, slave 경로). slave 쪽 fd 하나를 끝까지 열어 둔다 — 다 닫히면 master가 EIO."""
    master, slave = os.openpty()
    yield master, os.ttyname(slave)
    os.close(master)
    os.close(slave)


class FiosReceiver:
    """libfios `_fios_receive_thread`: `s` 크기 → (`w` n + 데이터 → 답) 반복.

    진짜 수신기는 다 받으면 멈추지만, 보내는 쪽이 `q`로 끝냈는지 보려고 그것까지 읽는다.
    """

    def __init__(self, fd: int, reply: bytes | None = b"ok"):
        self.fd, self.reply = fd, reply
        self.cmds: list[bytes] = []
        self.data = b""
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            self.cmds.append(_read(self.fd, FIOS_CMD))
            size = int(self.cmds[0][2:].rstrip(b"\0"), 16)
            while len(self.data) != size:
                self.cmds.append(_read(self.fd, FIOS_CMD))
                n = int(self.cmds[-1][2:].rstrip(b"\0"), 16)
                self.data += _read(self.fd, n)
                if self.reply is None:
                    return  # 답하지 않는 기기
                os.write(self.fd, self.reply.ljust(FIOS_CMD, b"\0"))
                if self.reply != b"ok":
                    return  # 거절당한 보내는 쪽은 거기서 멈춘다
            self.cmds.append(_read(self.fd, FIOS_CMD))
        except BaseException as e:  # 스레드 밖에서 단언한다
            self.error = e

    def join(self) -> None:
        self._thread.join(10)
        assert (self._thread.is_alive(), self.error) == (False, None)


def _expected_cmds(size: int) -> list[bytes]:
    chunks = [FIOS_MAX_PAYLOAD] * (size // FIOS_MAX_PAYLOAD)
    chunks += [size % FIOS_MAX_PAYLOAD] if size % FIOS_MAX_PAYLOAD else []
    return [_cmd(f"s 0x{size:08x}"), *(_cmd(f"w 0x{n:08x}") for n in chunks), _cmd("q")]


# ---- HID 프레이밍 ----


def test_reports_carry_the_frame_in_tagged_64_byte_reports_plus_a_flush():
    frame = b"DSTART" + json.dumps({"action": "fetch_firmware_version", "payload": {}}).encode()
    frame += b"DEND"
    reports = device.hid_reports("fetch_firmware_version", {})
    assert len(reports) == math.ceil(len(frame) / 63) + 1
    assert {(len(r), r[0]) for r in reports} == {(REPORT, 0x01)}
    assert b"".join(r[1:] for r in reports).rstrip(b"\0") == frame
    assert reports[-1] == b"\x01" + bytes(63)


def test_a_frame_that_fills_whole_reports_still_gets_one_flush_report():
    def frame(s: str) -> bytes:
        body = json.dumps({"action": "x", "payload": {"k": s}}).encode()
        return b"DSTART" + body + b"DEND"

    s = "a" * (2 * 63 - len(frame("")))
    assert len(frame(s)) == 2 * 63
    reports = device.hid_reports("x", {"k": s})
    assert len(reports) == 3
    assert reports[-1] == b"\x01" + bytes(63)


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        (b'..DSTART{"action": "a", "payload": {"v": 1}}DEND..', {"v": 1}),
        (b'DSTART{"action": "a"}DEND', {}),
        (b'DSTART{"action": "a", "payload": {"v"', None),  # 아직 덜 왔다
        (b"", None),
    ],
)
def test_parse_reply_returns_the_payload_once_the_frame_is_whole(raw, want):
    assert device.parse_reply(raw) == want


@pytest.mark.parametrize("raw", [b'DSTART{"payload": null}DEND', b"DSTART[1]DEND"])
def test_parse_reply_rejects_a_reply_that_is_not_an_object(raw):
    with pytest.raises(device.AnagramError, match="payload"):
        device.parse_reply(raw)


def test_hid_call_fails_instead_of_spinning_when_the_pedal_hangs_up():
    r, w = os.pipe()
    os.close(w)  # 읽을 수 있다고 나오는데 읽으면 빈 바이트다
    try:
        with pytest.raises(device.AnagramError, match="끊겼다"):
            device.hid_call(r, "x", {}, timeout=0.3)
    finally:
        os.close(r)


def test_parse_reply_rejects_a_broken_frame_with_what_arrived():
    with pytest.raises(device.AnagramError, match="DSTART\\{nope"):
        device.parse_reply(b"DSTART{nope}DEND")


def test_hid_call_returns_the_reply_payload(hid_factory):
    hid = hid_factory({"fetch_firmware_version": lambda req: {"data": {"version": "1.19.0"}}})
    got = device.hid_call(hid.host.fileno(), "fetch_firmware_version", {}, timeout=5)
    assert got == {"data": {"version": "1.19.0"}}
    assert hid.requests == [{"action": "fetch_firmware_version", "payload": {}}]


def test_hid_call_drops_a_stale_reply_left_from_an_earlier_exchange(hid_factory):
    hid = hid_factory({"b": lambda req: {"fresh": True}})
    for r in _frame_reports({"action": "a", "payload": {"stale": True}}):
        hid.dev.send(r)
    assert device.hid_call(hid.host.fileno(), "b", {}, timeout=5) == {"fresh": True}


def test_hid_call_times_out_when_the_pedal_does_not_answer(hid_factory):
    hid = hid_factory({})  # 모양이 틀린 요청에 기기는 아무 답도 하지 않는다
    with pytest.raises(TimeoutError, match='"nope"'):
        device.hid_call(hid.host.fileno(), "nope", {}, timeout=0.3)


# ---- 시리얼 ----


def test_serial_port_passes_every_byte_untouched_both_ways(pty):
    master, path = pty
    fd = device.open_serial(path)
    try:
        everything = bytes(range(256))  # \n·\r·^C·XON/XOFF·NUL 포함
        os.write(master, everything)
        assert device.read_exact(fd, 256, timeout=5) == everything
        device.write_all(fd, everything)
        assert _read(master, 256) == everything
    finally:
        os.close(fd)


def test_read_exact_reports_what_arrived_before_the_timeout(pty):
    master, path = pty
    fd = device.open_serial(path)
    try:
        os.write(master, b"ok")
        with pytest.raises(TimeoutError, match="b'ok'"):
            device.read_exact(fd, FIOS_CMD, timeout=0.3)
    finally:
        os.close(fd)


@pytest.mark.parametrize(
    "size", [1, FIOS_MAX_PAYLOAD, FIOS_MAX_PAYLOAD + 1, 3 * FIOS_MAX_PAYLOAD + 5]
)
def test_send_file_follows_the_libfios_exchange(pty, size):
    master, path = pty
    data = bytes((i * 7) % 256 for i in range(size))
    receiver = FiosReceiver(master)
    fd = device.open_serial(path)
    try:
        device.send_file(fd, data, timeout=5)
    finally:
        os.close(fd)
    receiver.join()
    assert receiver.data == data
    assert receiver.cmds == _expected_cmds(size)


def test_send_file_stops_when_the_pedal_answers_anything_but_ok(pty):
    master, path = pty
    receiver = FiosReceiver(master, reply=b"no")
    fd = device.open_serial(path)
    try:
        with pytest.raises(device.AnagramError, match="b'no"):
            device.send_file(fd, b"x" * 10, timeout=5)
    finally:
        os.close(fd)
    receiver.join()


def test_send_file_times_out_when_the_pedal_goes_quiet(pty):
    master, path = pty
    receiver = FiosReceiver(master, reply=None)
    fd = device.open_serial(path)
    try:
        with pytest.raises(TimeoutError):
            device.send_file(fd, b"x" * 10, timeout=0.3)
    finally:
        os.close(fd)
    receiver.join()


# ---- 한 파일 넣기 ----

PAGE = 2  # 가짜 페달의 목록 쪽 크기(진짜 크기는 모른다 — 여러 쪽을 넘기게 작게 둔다)


def _entry(i: int, original: str, size: int = 10000) -> dict:
    """Suite 번들 모의 목록의 항목 모양. 페달은 받은 파일 이름을 `C<n>`으로 바꾼다."""
    return {
        "id": i,
        "name": Path(original).stem,
        "category": "Amps",
        "file_name": f"C{i}.nam",
        "dir_name": "neural-models",
        "file_size": size,
        "tags": [],
        "uris": [],
        "gain": 0,
        "original_file_name": original,
    }


def _pedal(version="1.19.0", success=1, files=(), register=True, clamp=False, late=0):
    """(handlers, 페달 목록). register=False면 받고도 목록에 올리지 않는다. clamp=True면
    끝을 넘는 쪽에 빈 목록 대신 마지막 쪽을 다시 준다. late=n이면 받은 파일이 목록을 n번
    처음부터 읽은 뒤에야 나온다(덩어리마다 ok를 먼저 보내고 쓰는 libfios 수신기처럼)."""
    store, pending = list(files), []

    calls = []

    def page(req):
        calls.append(1)
        assert len(calls) < 100, "목록 읽기가 끝나지 않는다"  # 멈추지 않는 루프를 실패로 바꾼다
        if pending and req["payload"]["pageNum"] == 1:
            if pending[0] == 0:
                store.append(pending.pop())
                pending.clear()
            else:
                pending[0] -= 1
        n, last = req["payload"]["pageNum"], max(1, math.ceil(len(store) / PAGE))
        n = min(n, last) if clamp else n
        return {"data": store[(n - 1) * PAGE : n * PAGE]}

    def receive(req):
        if success == 1 and register:
            info = req["payload"]
            pending[:] = [late, _entry(len(store) + 1, info["fileName"], info["fileSize"])]
        return {"success": success}

    handlers = {
        "fetch_firmware_version": lambda req: {"data": {"version": version}},
        "find_user_files": page,
        "open_file_receiver": receive,
    }
    return handlers, store


def _listing(n: int) -> list[str]:
    """n개가 든 목록을 빈 쪽이 나올 때까지 읽는 요청들."""
    return ["find_user_files"] * (math.ceil(n / PAGE) + 1)


@pytest.fixture
def model(tmp_path) -> Path:
    path = tmp_path / "lib" / "123" / "456789.nam"
    path.parent.mkdir(parents=True)
    path.write_bytes(bytes(range(256)) * 40)  # 두 덩어리
    return path


OTHERS = [_entry(i, f"other{i}.nam") for i in (1, 2, 3)]


def test_put_file_opens_a_receiver_sends_the_file_and_returns_the_pedals_name(
    hid_factory, pty, model
):
    master, path = pty
    handlers, store = _pedal(files=OTHERS)
    hid = hid_factory(handlers)
    receiver = FiosReceiver(master)
    got = device.put_file(hid.host.fileno(), path, model)
    receiver.join()
    (new,) = [f for f in store if f["original_file_name"] == model.name]
    assert got == (f"/data/user-files/neural-models/{new['file_name']}", True)
    assert receiver.data == model.read_bytes()
    assert [r["action"] for r in hid.requests] == [
        "fetch_firmware_version",
        *_listing(len(OTHERS)),
        "open_file_receiver",
        *_listing(len(OTHERS) + 1),
    ]
    sent = next(r["payload"] for r in hid.requests if r["action"] == "open_file_receiver")
    # Suite가 파일을 가져올 때 보내는 값 그대로(설치 번들의 가져오기 처리)
    assert {k: v for k, v in sent.items() if k not in ("createdAt", "updatedAt")} == {
        "fileName": model.name,
        "fileSize": model.stat().st_size,
        "filePath": str(model),
        "dirName": "neural-models",
        "name": model.stem,
        "category": "Amps",
        "tags": [],
        "uris": [],
        "gain": 0,
        "isFirmware": False,
    }
    assert sent["createdAt"] == sent["updatedAt"]
    assert sent["createdAt"].endswith("Z")
    assert datetime.fromisoformat(sent["createdAt"]).utcoffset().total_seconds() == 0
    assert {"pageNum": 1, "selectedDir": "neural-models"} in [r["payload"] for r in hid.requests]


def test_put_file_leaves_a_model_already_on_the_pedal_alone(hid_factory, pty, model):
    master, path = pty
    there = _entry(7, model.name, model.stat().st_size)
    handlers, store = _pedal(files=[*OTHERS, there])
    hid = hid_factory(handlers)
    got = device.put_file(hid.host.fileno(), path, model)
    assert got == (f"/data/user-files/neural-models/{there['file_name']}", False)
    assert [r["action"] for r in hid.requests] == [
        "fetch_firmware_version",
        *_listing(len(store)),
    ]
    assert select.select([master], [], [], 0.2)[0] == []  # 시리얼로 아무것도 오지 않았다


def test_put_file_refuses_a_same_named_model_of_another_size(hid_factory, pty, model):
    handlers, _ = _pedal(files=[_entry(7, model.name, model.stat().st_size - 1)])
    hid = hid_factory(handlers)
    with pytest.raises(device.AnagramError, match=r"크기.*지운"):
        device.put_file(hid.host.fileno(), pty[1], model)
    assert "open_file_receiver" not in [r["action"] for r in hid.requests]


def test_put_file_waits_for_the_pedal_to_list_the_file(hid_factory, pty, model):
    master, path = pty
    handlers, store = _pedal(files=OTHERS, late=2)
    hid = hid_factory(handlers)
    receiver = FiosReceiver(master)
    got = device.put_file(hid.host.fileno(), path, model)
    receiver.join()
    assert got == (f"/data/user-files/neural-models/{store[-1]['file_name']}", True)
    assert store[-1]["original_file_name"] == model.name


def test_put_file_stops_listing_when_the_pedal_repeats_its_last_page(hid_factory, pty, model):
    master, path = pty
    handlers, store = _pedal(files=OTHERS, clamp=True)
    hid = hid_factory(handlers)
    receiver = FiosReceiver(master)
    got = device.put_file(hid.host.fileno(), path, model)
    receiver.join()
    assert got == (f"/data/user-files/neural-models/{store[-1]['file_name']}", True)


def test_put_file_fails_when_the_sent_file_does_not_show_up(hid_factory, pty, model, monkeypatch):
    monkeypatch.setattr(device, "LIST_WAIT_S", 0)
    master, path = pty
    handlers, _ = _pedal(files=OTHERS, register=False)
    hid = hid_factory(handlers)
    receiver = FiosReceiver(master)
    with pytest.raises(device.AnagramError, match=f"{model.name}.*목록"):
        device.put_file(hid.host.fileno(), path, model)
    receiver.join()


@pytest.mark.parametrize(
    "reply",
    [{"data": "x"}, {}, {"data": [{"id": 1}]}, {"data": [7]}],
)
def test_put_file_rejects_a_file_list_it_cannot_read(hid_factory, pty, model, reply):
    handlers, _ = _pedal()
    handlers["find_user_files"] = lambda req: reply
    hid = hid_factory(handlers)
    with pytest.raises(device.AnagramError, match="목록"):
        device.put_file(hid.host.fileno(), pty[1], model)


def test_a_transfer_that_breaks_off_says_how_to_recover(hid_factory, pty, model):
    master, path = pty
    handlers, _ = _pedal()
    hid = hid_factory(handlers)
    receiver = FiosReceiver(master, reply=b"no")
    with pytest.raises(device.AnagramError, match=r"껐다 켜.*지운"):
        device.put_file(hid.host.fileno(), path, model)
    receiver.join()


@pytest.mark.parametrize("version", ["1.12.9", "v0.99.0"])
def test_put_file_refuses_firmware_older_than_1_13(hid_factory, pty, model, version):
    hid = hid_factory(_pedal(version=version)[0])
    with pytest.raises(device.AnagramError, match=f"{version}.*1\\.13"):
        device.put_file(hid.host.fileno(), pty[1], model)
    assert [r["action"] for r in hid.requests] == ["fetch_firmware_version"]


@pytest.mark.parametrize("version", ["v1.13.0", "1.20.0", "2.0"])
def test_put_file_accepts_firmware_from_1_13(hid_factory, pty, model, version):
    master, path = pty
    hid = hid_factory(_pedal(version=version)[0])
    receiver = FiosReceiver(master)
    device.put_file(hid.host.fileno(), path, model)
    receiver.join()
    assert receiver.data == model.read_bytes()


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        ({"data": {"version": "beta"}}, "beta"),
        ({"data": {}}, "펌웨어"),
        ({}, "펌웨어"),
    ],
)
def test_put_file_rejects_a_firmware_reply_it_cannot_read(hid_factory, pty, model, reply, message):
    hid = hid_factory({"fetch_firmware_version": lambda req: reply})
    with pytest.raises(device.AnagramError, match=message):
        device.put_file(hid.host.fileno(), pty[1], model)


@pytest.mark.parametrize("success", [0, None])
def test_put_file_sends_nothing_when_the_receiver_does_not_open(hid_factory, pty, model, success):
    master, path = pty
    hid = hid_factory(_pedal(success=success)[0])
    with pytest.raises(device.AnagramError, match="open_file_receiver"):
        device.put_file(hid.host.fileno(), path, model)
    assert select.select([master], [], [], 0.2)[0] == []  # 시리얼로 아무것도 오지 않았다


# ---- 기기 찾기(sysfs) ----

ANAGRAM = (0x2FA6, 0x2500)
VENDOR_PAGE = b"\x06\x00\xff\x09\x01"  # Usage Page (0xFF00)
GENERIC_PAGE = b"\x05\x01\x09\x06"  # Usage Page (Generic Desktop)


def _sysfs(root: Path, hid=(), tty=()) -> Path:
    """hid: (이름, (vid, pid), 보고서 서술자), tty: (이름, (vid, pid) | None)."""
    sys_root = root / "sys"
    for name, (vid, pid), desc in hid:
        dev = sys_root / "devices" / "hid" / name
        dev.mkdir(parents=True)
        (dev / "uevent").write_text(
            f"DRIVER=hid-generic\nHID_ID=0003:{vid:08X}:{pid:08X}\nHID_NAME=x\n", encoding="utf-8"
        )
        (dev / "report_descriptor").write_bytes(desc)
        cls = sys_root / "class" / "hidraw" / name
        cls.mkdir(parents=True)
        (cls / "device").symlink_to(dev)
    for name, ids in tty:
        usb = sys_root / "devices" / "usb" / name
        iface = usb / "1-1:1.0"
        iface.mkdir(parents=True)
        if ids is not None:
            (usb / "idVendor").write_text(f"{ids[0]:04x}\n", encoding="utf-8")
            (usb / "idProduct").write_text(f"{ids[1]:04x}\n", encoding="utf-8")
        cls = sys_root / "class" / "tty" / name
        cls.mkdir(parents=True)
        (cls / "device").symlink_to(iface)
    return sys_root


def test_find_hidraw_picks_the_anagram_control_interface(tmp_path):
    sys_root = _sysfs(
        tmp_path,
        hid=[
            ("hidraw0", (0x046D, 0xC52B), VENDOR_PAGE),  # 다른 기기
            ("hidraw1", ANAGRAM, GENERIC_PAGE),  # 같은 기기의 다른 인터페이스
            ("hidraw2", ANAGRAM, VENDOR_PAGE),
        ],
    )
    assert device.find_hidraw(sys_root, tmp_path / "dev") == tmp_path / "dev" / "hidraw2"


def test_find_hidraw_falls_back_to_any_anagram_interface(tmp_path):
    sys_root = _sysfs(tmp_path, hid=[("hidraw3", ANAGRAM, GENERIC_PAGE)])
    assert device.find_hidraw(sys_root, tmp_path / "dev") == tmp_path / "dev" / "hidraw3"


def test_find_serial_picks_the_anagram_acm_port(tmp_path):
    sys_root = _sysfs(
        tmp_path, tty=[("ttyACM0", (0x2341, 0x0043)), ("ttyACM1", ANAGRAM), ("ttyACM2", None)]
    )
    assert device.find_serial(sys_root, tmp_path / "dev") == tmp_path / "dev" / "ttyACM1"


@pytest.mark.parametrize(
    ("hid", "tty"),
    [
        ((), ()),  # 아무것도 안 붙었다
        ([("hidraw0", (0x046D, 0xC52B), VENDOR_PAGE)], [("ttyACM0", (0x2341, 0x0043))]),
    ],
)
def test_finding_nothing_says_which_drivers_to_load(tmp_path, hid, tty):
    sys_root = _sysfs(tmp_path, hid=hid, tty=tty)
    for find in (device.find_hidraw, device.find_serial):
        with pytest.raises(device.AnagramError, match="modprobe"):
            find(sys_root, tmp_path / "dev")


@pytest.mark.parametrize(
    ("locked", "hint"),
    [("hidraw0", "udev"), ("ttyACM0", "dialout")],
)
@pytest.mark.skipif(os.geteuid() == 0, reason="root는 권한 비트를 무시한다")
def test_upload_says_how_to_grant_access_to_a_locked_node(tmp_path, model, locked, hint):
    sys_root = _sysfs(tmp_path, hid=[("hidraw0", ANAGRAM, VENDOR_PAGE)], tty=[("ttyACM0", ANAGRAM)])
    dev_root = tmp_path / "dev"
    dev_root.mkdir()
    for name in ("hidraw0", "ttyACM0"):
        (dev_root / name).touch(mode=0o000 if name == locked else 0o600)
    with pytest.raises(device.AnagramError, match=f"{locked}.*{hint}"):
        device.upload(model, sys_root, dev_root)


# ---- WSL에 붙이기(usbipd-win을 WSL에서 부른다) ----
# 가짜 usbipd.exe·powershell.exe·udevadm은 진짜처럼 따로 뜨는 프로그램이다(종료 코드·출력).
# usbipd 동작은 usbipd-win 5.3.0 소스(CommandHandlersCli.cs·Wsl.cs)를 따랐다. Anagram 항목의
# InstanceId 꼴은 이 PC의 다른 장치 `state` 출력에서 짐작했다(페달을 꽂고 본 적은 없다).

FAKE_TOOL = """\
import json, os, sys
from pathlib import Path

env, tool, args = os.environ, Path(sys.argv[0]).name, sys.argv[1:]
with open(env["FAKE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps([tool, *args]) + "\\n")
state = Path(env["FAKE_STATE"])
s = json.loads(state.read_text(encoding="utf-8"))
match [tool, *args]:
    case ["usbipd.exe", "state"]:
        if warn := env.get("FAKE_STDERR"):  # WSL 상호 운용이 stderr에 남기는 경고 같은 것
            print(warn, file=sys.stderr)
        print(env["FAKE_STATE_OUT"] if "FAKE_STATE_OUT" in env else json.dumps(s, indent=2), end="")
    case ["usbipd.exe", "attach", "--wsl", "--busid", busid]:
        d = next(d for d in s["Devices"] if d["BusId"] == busid)
        if d["PersistedGuid"] is None:
            sys.exit("usbipd: error: Device is not shared; "
                     f"run 'usbipd bind --busid {busid}' as administrator first.")
        if err := env.get("FAKE_ATTACH_ERROR"):
            print(err)
            sys.exit(f"usbipd: error: Failed to attach device with busid '{busid}'.")
        d["ClientIPAddress"] = "172.20.0.1"
        state.write_text(json.dumps(s), encoding="utf-8")
        if sys_root := env.get("FAKE_SYS"):  # 붙으면 커널이 노드를 만든다
            os.rename(f"{sys_root}/class-off", f"{sys_root}/class")
    case ["powershell.exe", "-NoProfile", "-Command", command]:
        if env.get("FAKE_UAC") != "yes":
            sys.exit("Start-Process : This command cannot be run due to the error: "
                     "The operation was canceled by the user.")
        for d in s["Devices"]:
            if f"'{d['BusId']}'" in command:
                d["PersistedGuid"] = "8f3d2a1c-0000-4000-8000-000000000001"
        state.write_text(json.dumps(s), encoding="utf-8")
    case ["udevadm", "settle", *_]:
        pass
    case _:
        sys.exit(f"가짜가 모르는 호출: {[tool, *args]}")
"""


def _usb(busid, vid_pid="2FA6&PID_2500", shared=False, attached=False) -> dict:
    return {
        "BusId": busid,
        "ClientIPAddress": "172.20.0.1" if attached else None,
        "Description": "Anagram",
        "InstanceId": f"USB\\VID_{vid_pid}\\5&287B7902&0&4",
        "IsForced": False,
        "PersistedGuid": "8f3d2a1c-0000-4000-8000-000000000001" if shared else None,
        "StubInstanceId": None,
    }


CAMERA = _usb("2-6", "04F2&PID_B766")


@pytest.fixture(autouse=True)
def no_windows(tmp_path, monkeypatch):
    """어느 테스트도 이 PC의 진짜 usbipd·PowerShell을 부르지 않는다."""
    monkeypatch.setattr(device, "USBIPD", tmp_path / "no-usbipd.exe")
    monkeypatch.setenv("PATH", os.defpath)


class FakeWindows:
    def __init__(self, root: Path, monkeypatch):
        self.root, self.monkeypatch = root, monkeypatch
        bin_dir = root / "bin"
        bin_dir.mkdir()
        tool = bin_dir / "fake_tool.py"
        tool.write_text(f"#!{sys.executable}\n{FAKE_TOOL}", encoding="utf-8")
        tool.chmod(0o755)
        for name in ("usbipd.exe", "powershell.exe", "udevadm"):
            (bin_dir / name).symlink_to(tool)
        monkeypatch.setattr(device, "USBIPD", bin_dir / "usbipd.exe")
        monkeypatch.setenv("PATH", f"{bin_dir}:{os.defpath}")
        monkeypatch.setenv("FAKE_LOG", str(root / "calls.jsonl"))
        monkeypatch.setenv("FAKE_STATE", str(root / "state.json"))

    def devices(self, *devices: dict, **env: str) -> None:
        (self.root / "state.json").write_text(json.dumps({"Devices": list(devices)}), "utf-8")
        for k, v in env.items():
            self.monkeypatch.setenv(f"FAKE_{k}", v)

    def hidden_pedal(self, sys_root: Path) -> None:
        """페달 노드는 attach가 성공해야 보인다."""
        (sys_root / "class").rename(sys_root / "class-off")
        self.monkeypatch.setenv("FAKE_SYS", str(sys_root))

    def calls(self) -> list[list[str]]:
        log = self.root / "calls.jsonl"
        return [json.loads(line) for line in log.read_text("utf-8").splitlines()]


@pytest.fixture
def win(tmp_path, monkeypatch) -> FakeWindows:
    root = tmp_path / "win"
    root.mkdir()
    return FakeWindows(root, monkeypatch)


def _pedal_sysfs(tmp_path) -> Path:
    return _sysfs(tmp_path, hid=[("hidraw0", ANAGRAM, VENDOR_PAGE)], tty=[("ttyACM0", ANAGRAM)])


STATE = ["usbipd.exe", "state"]
ATTACH = ["usbipd.exe", "attach", "--wsl", "--busid", "1-4"]
SETTLE = ["udevadm", "settle", "--timeout=10"]


def test_attach_hands_a_shared_pedal_to_wsl(tmp_path, win):
    sys_root = _pedal_sysfs(tmp_path)
    win.hidden_pedal(sys_root)
    win.devices(CAMERA, _usb("1-4", shared=True))
    nodes = device.attach(sys_root, tmp_path / "dev")
    assert nodes == (tmp_path / "dev" / "hidraw0", tmp_path / "dev" / "ttyACM0")
    assert win.calls() == [STATE, ATTACH, SETTLE]


def test_attach_asks_windows_once_to_share_the_pedal(tmp_path, win, capsys):
    sys_root = _pedal_sysfs(tmp_path)
    win.hidden_pedal(sys_root)
    win.devices(_usb("1-4"), UAC="yes")
    device.attach(sys_root, tmp_path / "dev")
    bind = (
        f"Start-Process -FilePath '{device.USBIPD_WIN}' -ArgumentList 'bind','--busid','1-4' "
        "-Verb RunAs -Wait -WindowStyle Hidden"
    )
    assert win.calls() == [
        STATE,
        ["powershell.exe", "-NoProfile", "-Command", bind],
        STATE,
        ATTACH,
        SETTLE,
    ]
    assert "관리자 확인 창" in capsys.readouterr().err


def test_attach_stops_when_sharing_is_declined(tmp_path, win):
    win.devices(_usb("1-4"), UAC="no")
    with pytest.raises(device.AnagramError, match="'예'"):
        device.attach(_pedal_sysfs(tmp_path), tmp_path / "dev")
    assert [c[0] for c in win.calls()] == ["usbipd.exe", "powershell.exe", "usbipd.exe"]


@pytest.mark.parametrize(
    "devices",
    [
        (),  # 아무것도 안 꽂혔다
        (CAMERA,),
        ({**_usb("1-4", shared=True), "BusId": None},),  # 공유 등록만 남고 뽑혀 있다
    ],
)
def test_attach_says_to_plug_in_a_pedal_windows_does_not_see(tmp_path, win, devices):
    win.devices(*devices)
    with pytest.raises(device.AnagramError, match="USB 케이블"):
        device.attach(_pedal_sysfs(tmp_path), tmp_path / "dev")
    assert win.calls() == [STATE]


def test_attach_passes_on_why_usbipd_could_not_attach(tmp_path, win):
    busy = "WSL usbip: error: Attach Request for 1-4 failed - Device busy (exported)"
    win.devices(_usb("1-4", shared=True), ATTACH_ERROR=busy)
    with pytest.raises(device.AnagramError) as e:
        device.attach(_pedal_sysfs(tmp_path), tmp_path / "dev")
    assert busy in str(e.value)
    assert 'taskkill.exe /F /IM "Darkglass Suite.exe"' in str(e.value)


def test_attach_says_which_drivers_to_load_when_no_node_appears(tmp_path, win, monkeypatch):
    monkeypatch.setattr(device, "ATTACH_WAIT_S", 0)
    win.devices(_usb("1-4", shared=True, attached=True))  # 이미 붙었는데 노드가 없다
    with pytest.raises(device.AnagramError, match="modprobe"):
        device.attach(_sysfs(tmp_path), tmp_path / "dev")
    assert win.calls() == [STATE]


@pytest.mark.parametrize("out", ["", "usbipd: error: not installed", '{"Devices": 1}', "[]"])
def test_attach_rejects_state_it_cannot_read(tmp_path, win, out):
    win.devices(STATE_OUT=out)
    with pytest.raises(device.AnagramError, match="usbipd state"):
        device.attach(_pedal_sysfs(tmp_path), tmp_path / "dev")


def test_upload_hands_the_pedal_to_wsl_when_wsl_does_not_see_it(tmp_path, win, model, monkeypatch):
    sys_root, dev_root = _pedal_sysfs(tmp_path), tmp_path / "dev"
    dev_root.mkdir()
    for name in ("hidraw0", "ttyACM0"):
        (dev_root / name).touch(mode=0o600)
    win.hidden_pedal(sys_root)
    win.devices(_usb("1-4", shared=True))
    put = mock.create_autospec(device.put_file, return_value=("/data/x/C7.nam", True))
    monkeypatch.setattr(device, "put_file", put)
    assert device.upload(model, sys_root, dev_root) == ("/data/x/C7.nam", True)
    put.assert_called_once_with(mock.ANY, dev_root / "ttyACM0", model)
    assert win.calls() == [STATE, ATTACH, SETTLE]


def test_attach_reads_state_past_a_warning_on_stderr(tmp_path, win):
    sys_root = _pedal_sysfs(tmp_path)
    win.hidden_pedal(sys_root)
    win.devices(_usb("1-4", shared=True), STDERR="<3>WSL (123) ERROR: UtilTranslatePathList")
    assert device.attach(sys_root, tmp_path / "dev")[1] == tmp_path / "dev" / "ttyACM0"


def test_attach_says_to_install_usbipd_when_it_is_missing(tmp_path):
    with pytest.raises(device.AnagramError, match="winget install usbipd"):
        device.attach(_pedal_sysfs(tmp_path), tmp_path / "dev")


def test_attach_waits_for_nodes_the_kernel_makes_after_usbipd_returns(tmp_path, win):
    sys_root = _pedal_sysfs(tmp_path)
    (sys_root / "class").rename(sys_root / "class-off")  # 가짜 attach는 노드를 만들지 않는다
    win.devices(_usb("1-4", shared=True))
    later = threading.Timer(0.6, (sys_root / "class-off").rename, [sys_root / "class"])
    later.start()
    try:
        assert device.attach(sys_root, tmp_path / "dev")[0] == tmp_path / "dev" / "hidraw0"
    finally:
        later.join()


def test_attach_looks_the_nodes_up_again_once_udev_has_settled(tmp_path, win, monkeypatch):
    """제조사 인터페이스가 늦게 올라와도 그것을 고른다."""
    sys_root = _sysfs(
        tmp_path, hid=[("hidraw0", ANAGRAM, GENERIC_PAGE)], tty=[("ttyACM0", ANAGRAM)]
    )
    win.devices(_usb("1-4", shared=True, attached=True))
    real_run = device.subprocess.run

    def run(args, **kw):
        if args[0] == "udevadm":  # settle 동안 남은 인터페이스가 등록된다
            _sysfs(tmp_path / "late", hid=[("hidraw1", ANAGRAM, VENDOR_PAGE)])
            late = tmp_path / "late" / "sys"
            (sys_root / "class" / "hidraw" / "hidraw1").mkdir()
            (sys_root / "class" / "hidraw" / "hidraw1" / "device").symlink_to(
                late / "devices" / "hid" / "hidraw1"
            )
        return real_run(args, **kw)

    monkeypatch.setattr(device.subprocess, "run", run)
    assert device.attach(sys_root, tmp_path / "dev")[0] == tmp_path / "dev" / "hidraw1"
