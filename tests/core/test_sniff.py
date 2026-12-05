import pytest

from echo_wall_clock.bluetooth import sniff

CLOCK = "F8:54:B8:9B:20:E6"
ADAPTER = "/org/bluez/hci0"


def test_adapter_index():
    assert sniff.adapter_index("/org/bluez/hci0") == 0
    assert sniff.adapter_index("/org/bluez/hci12/") == 12
    with pytest.raises(ValueError):
        sniff.adapter_index("/org/bluez")


def test_sniff_command():
    # As btmon showed it going to the clock's connection (handle 512):
    # Sniff Mode (0x02|0x0003), max and min 500 ms, attempt 4, timeout 1.
    assert sniff.sniff_command(512).hex(" ") == "01 03 08 0a 00 02 20 03 20 03 04 00 01 00"


def test_conn_handle():
    request = sniff.conn_info_request(CLOCK)
    assert len(request) == 24
    assert request[:7].hex(":") == "e6:20:9b:b8:54:f8:01"
    # What the kernel writes back after the request: handle, then the address.
    request[8:16] = bytes.fromhex("0002") + bytes.fromhex("e6209bb854f8")
    assert sniff.conn_handle(request, CLOCK) == 512
    with pytest.raises(OSError):
        sniff.conn_handle(request, "00:11:22:33:44:55")


@pytest.mark.parametrize(
    ("error", "results"),
    [
        (None, [True]),
        (PermissionError(1, "Operation not permitted"), [False]),
        (OSError("no connection"), []),
        (ValueError("not a BlueZ adapter path"), []),
    ],
)
async def test_request_reports_what_happened(monkeypatch, error, results):
    asked = []

    def ask(adapter, address):
        asked.append((adapter, address))
        if error:
            raise error

    monkeypatch.setattr(sniff, "_request_sniff", ask)
    reported = []
    await sniff.request_sniff(ADAPTER, CLOCK, reported.append)
    assert asked == [(ADAPTER, CLOCK)]
    assert reported == results


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("Name:\tpython3\nCapEff:\t000001ffffffffff\n", True),
        ("Name:\tpython3\nCapEff:\t0000000000000000\n", False),
        ("Name:\tpython3\nCapEff:\t0000000000002000\n", True),
        ("Name:\tpython3\n", True),
    ],
)
def test_can_request_sniff_reads_the_capability(tmp_path, status, expected):
    path = tmp_path / "status"
    path.write_text(status)
    assert sniff.can_request_sniff(path) is expected


def test_can_request_sniff_without_proc(tmp_path):
    assert sniff.can_request_sniff(tmp_path / "missing") is True
