import asyncio
import contextlib
import errno
import logging
import socket
import struct
from collections.abc import Awaitable, Callable

_LOGGER = logging.getLogger(__name__)

DATA_CHANNEL = 4
CONNECT_TIMEOUT = 8
ATTEMPTS = 3
# The first try right after the link comes up is sometimes reset while
# encryption is still being set up.
RETRY_DELAY = 0.3
IDLE_SECONDS = 2.0
# A link the controller has lost while BlueZ still reports the clock connected accepts
# data into its buffer and never drains it: only a deadline ends such a send.
SEND_TIMEOUT = 10.0

# <linux/bluetooth.h>
SOL_BLUETOOTH = 274
BT_SECURITY = 4
BT_SECURITY_MEDIUM = 2  # authenticated link key, encrypted

BLOCKED = {errno.EAFNOSUPPORT, errno.EPERM, errno.EACCES}


class SocketsBlocked(OSError):
    pass


def _classified(err: OSError) -> OSError:
    return SocketsBlocked(err.errno, err.strerror) if err.errno in BLOCKED else err


class RfcommLink:
    def __init__(
        self,
        sock: socket.socket,
        on_idle: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._sock = sock
        self._loop = asyncio.get_running_loop()
        self._on_idle = on_idle
        self._idle: asyncio.TimerHandle | None = None
        self._idling: asyncio.Task | None = None
        self._touch()

    def _touch(self) -> None:
        if self._on_idle is None:
            return
        if self._idle is not None:
            self._idle.cancel()
        self._idle = self._loop.call_later(IDLE_SECONDS, self._go_idle)

    def _go_idle(self) -> None:
        self._idle = None
        self._idling = self._loop.create_task(self._on_idle())

    async def send(self, data: bytes) -> None:
        try:
            await asyncio.wait_for(self._loop.sock_sendall(self._sock, data), SEND_TIMEOUT)
        except TimeoutError:
            self.close()
            raise
        self._touch()

    async def recv(self) -> bytes:
        data = await self._loop.sock_recv(self._sock, 4096)
        self._touch()
        return data

    def close(self) -> None:
        if self._idle is not None:
            self._idle.cancel()
            self._idle = None
        if self._idling is not None:
            self._idling.cancel()
            self._idling = None
        # A recv still pending on a closed descriptor never wakes: shut the socket down so it
        # reads EOF, and close the descriptor only after the loop has delivered that.
        with contextlib.suppress(OSError):
            self._sock.shutdown(socket.SHUT_RDWR)
        self._loop.call_later(0, self._sock.close)


def _connect(address: str, local: str) -> socket.socket:
    try:
        sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    except OSError as err:
        raise _classified(err) from err
    try:
        sock.setsockopt(SOL_BLUETOOTH, BT_SECURITY, struct.pack("BB", BT_SECURITY_MEDIUM, 0))
        try:
            sock.bind((local, 0))
        except OSError as err:
            raise _classified(err) from err
        sock.settimeout(CONNECT_TIMEOUT)
        sock.connect((address, DATA_CHANNEL))
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


async def open_link(
    address: str, local: str, on_idle: Callable[[], Awaitable[None]] | None = None
) -> RfcommLink:
    loop = asyncio.get_running_loop()

    async def attempt() -> RfcommLink:
        return RfcommLink(await loop.run_in_executor(None, _connect, address, local), on_idle)

    for number in range(1, ATTEMPTS):
        try:
            return await attempt()
        except OSError as err:
            _LOGGER.debug("RFCOMM attempt %d: %s", number, err)
            await asyncio.sleep(RETRY_DELAY)
    return await attempt()
