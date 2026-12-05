import asyncio
import errno
import socket

import pytest

from echo_wall_clock.bluetooth import rfcomm

CLOCK = "F8:54:B8:9B:20:E6"
LOCAL = "00:1A:7D:DA:71:01"


@pytest.fixture
def idles():
    calls = []

    async def on_idle():
        calls.append(1)

    on_idle.calls = calls
    return on_idle


async def test_idle_after_quiet(idles, monkeypatch):
    monkeypatch.setattr(rfcomm, "IDLE_SECONDS", 0.05)
    ours, theirs = socket.socketpair()
    ours.setblocking(False)
    link = rfcomm.RfcommLink(ours, idles)
    try:
        await link.send(b"time")
        await asyncio.sleep(0.03)
        await link.send(b"alert")  # traffic restarts the wait
        await asyncio.sleep(0.03)
        assert idles.calls == []
        await asyncio.sleep(0.05)
        assert len(idles.calls) == 1

        theirs.send(b"reply")
        assert await link.recv() == b"reply"
        await asyncio.sleep(0.08)
        assert len(idles.calls) == 2
    finally:
        link.close()
        theirs.close()


async def test_not_idle_after_close(idles, monkeypatch):
    monkeypatch.setattr(rfcomm, "IDLE_SECONDS", 0.05)
    ours, theirs = socket.socketpair()
    link = rfcomm.RfcommLink(ours, idles)
    link.close()
    theirs.close()
    await asyncio.sleep(0.08)
    assert idles.calls == []


async def test_without_callback_nothing_is_scheduled(monkeypatch):
    monkeypatch.setattr(rfcomm, "IDLE_SECONDS", 0.01)
    ours, theirs = socket.socketpair()
    link = rfcomm.RfcommLink(ours)
    await asyncio.sleep(0.03)
    link.close()
    theirs.close()


async def test_recv_is_empty_once_the_clock_hangs_up():
    ours, theirs = socket.socketpair()
    ours.setblocking(False)
    link = rfcomm.RfcommLink(ours)
    theirs.close()
    assert await link.recv() == b""
    link.close()


async def test_open_retries_the_first_reset(monkeypatch):
    monkeypatch.setattr(rfcomm, "RETRY_DELAY", 0)
    ours, theirs = socket.socketpair()
    attempts = []

    def connect(address, local):
        attempts.append((address, local))
        if len(attempts) < 3:
            raise ConnectionResetError
        return ours

    monkeypatch.setattr(rfcomm, "_connect", connect)
    link = await rfcomm.open_link(CLOCK, LOCAL)
    assert attempts == [(CLOCK, LOCAL)] * 3
    link.close()
    theirs.close()


async def test_open_gives_up_after_three_attempts(monkeypatch):
    monkeypatch.setattr(rfcomm, "RETRY_DELAY", 0)
    attempts = []

    def connect(address, local):
        attempts.append(1)
        raise ConnectionResetError

    monkeypatch.setattr(rfcomm, "_connect", connect)
    with pytest.raises(ConnectionResetError):
        await rfcomm.open_link(CLOCK, LOCAL)
    assert len(attempts) == 3


def test_connect_secures_the_link_before_connecting(monkeypatch):
    log = []

    class FakeSocket:
        def __init__(self, *args):
            log.append(("socket", args))

        def setsockopt(self, level, name, value):
            log.append(("setsockopt", level, name, value))

        def bind(self, address):
            log.append(("bind", address))

        def settimeout(self, timeout):
            log.append(("settimeout", timeout))

        def connect(self, address):
            log.append(("connect", address))

        def setblocking(self, flag):
            log.append(("setblocking", flag))

    monkeypatch.setattr(socket, "AF_BLUETOOTH", 31, raising=False)
    monkeypatch.setattr(socket, "BTPROTO_RFCOMM", 3, raising=False)
    monkeypatch.setattr(socket, "socket", FakeSocket)
    rfcomm._connect(CLOCK, LOCAL)
    assert log[1:] == [
        ("setsockopt", 274, 4, b"\x02\x00"),
        ("bind", (LOCAL, 0)),
        ("settimeout", 8),
        ("connect", (CLOCK, 4)),
        ("setblocking", False),
    ]


@pytest.mark.parametrize("code", [errno.EAFNOSUPPORT, errno.EPERM, errno.EACCES])
@pytest.mark.parametrize("step", ["socket", "bind"])
def test_a_blocked_socket_is_told_apart(monkeypatch, code, step):
    class FakeSocket:
        def __init__(self, *args):
            if step == "socket":
                raise OSError(code, "no")

        def setsockopt(self, *args):
            pass

        def bind(self, address):
            raise OSError(code, "no")

        def close(self):
            pass

    monkeypatch.setattr(socket, "AF_BLUETOOTH", 31, raising=False)
    monkeypatch.setattr(socket, "BTPROTO_RFCOMM", 3, raising=False)
    monkeypatch.setattr(socket, "socket", FakeSocket)
    with pytest.raises(rfcomm.SocketsBlocked) as raised:
        rfcomm._connect(CLOCK, LOCAL)
    assert raised.value.errno == code


def test_other_errors_are_not_a_block(monkeypatch):
    class FakeSocket:
        def __init__(self, *args):
            pass

        def setsockopt(self, *args):
            pass

        def bind(self, address):
            raise OSError(errno.EADDRINUSE, "taken")

        def close(self):
            pass

    monkeypatch.setattr(socket, "AF_BLUETOOTH", 31, raising=False)
    monkeypatch.setattr(socket, "BTPROTO_RFCOMM", 3, raising=False)
    monkeypatch.setattr(socket, "socket", FakeSocket)
    with pytest.raises(OSError) as raised:
        rfcomm._connect(CLOCK, LOCAL)
    assert not isinstance(raised.value, rfcomm.SocketsBlocked)


async def test_a_send_that_never_completes_closes_the_link(monkeypatch):
    monkeypatch.setattr(rfcomm, "SEND_TIMEOUT", 0.05)
    ours, theirs = socket.socketpair()
    ours.setblocking(False)
    link = rfcomm.RfcommLink(ours)
    receiving = asyncio.ensure_future(link.recv())
    try:
        with pytest.raises(TimeoutError):
            await link.send(bytes(100_000_000))
        assert await asyncio.wait_for(receiving, 1) == b""
    finally:
        theirs.close()
