"""테스트 중 외부 네트워크 차단(머지 바 2). 루프백과 AF_UNIX만 허용한다.

한계: spawn으로 띄운 워커 프로세스에는 이 가드가 없다.
"""

import os
import socket

import pytest

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex


class NetworkBlockedError(RuntimeError):
    """OSError가 아니므로 `except OSError` 재시도 경로가 삼키지 못한다."""


def _check(sock: socket.socket, address) -> None:
    if sock.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in _LOOPBACK_HOSTS:
        raise NetworkBlockedError(f"테스트 중 외부 네트워크 연결 차단: {address!r}")


def _guarded_connect(self, address):
    _check(self, address)
    return _original_connect(self, address)


def _guarded_connect_ex(self, address):
    _check(self, address)
    return _original_connect_ex(self, address)


socket.socket.connect = _guarded_connect
socket.socket.connect_ex = _guarded_connect_ex


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch):
    """임시 폴더에 쓰는 테스트에서 fsync는 시간만 쓴다(#56). 실사용 코드는 그대로다.

    fsync 순서를 보는 테스트는 자기 `monkeypatch`로 다시 덮어써 확인한다.
    """
    monkeypatch.setattr(os, "fsync", lambda fd: None)
