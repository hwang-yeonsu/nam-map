import socket

import pytest
from conftest import NetworkBlockedError


def test_non_loopback_connect_is_blocked():
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s,
        pytest.raises(NetworkBlockedError, match=r"192\.0\.2\.1"),
    ):
        s.connect(("192.0.2.1", 80))


def test_non_loopback_connect_ex_is_blocked():
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s,
        pytest.raises(NetworkBlockedError, match=r"192\.0\.2\.1"),
    ):
        s.connect_ex(("192.0.2.1", 80))


def test_hostname_connect_is_blocked_without_resolution():
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s,
        pytest.raises(NetworkBlockedError, match=r"example\.com"),
    ):
        s.connect(("example.com", 443))


def test_blocked_error_is_not_an_oserror():
    # except OSError 재시도 경로가 삼키지 못하게 한다
    assert issubclass(NetworkBlockedError, OSError) is False


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_loopback_connect_is_allowed(host):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.connect((host, port))
            assert client.getpeername() == ("127.0.0.1", port)


def test_loopback_connect_ex_returns_zero():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            assert client.connect_ex(server.getsockname()) == 0
