"""Unit tests for applied_motion.backends.edcon_mailbox (serialised, polling PNU mailbox access).

No hardware or network connection required. ``_FakeMailboxClient`` stands in for the pymodbus client of one CMMT
drive: after Exec is set, the drive reports "busy" (the request code) for ``busy_polls`` reads of the Exec register
and then "done"; the data returned is computed from the PNU in register 500 *at completion time*, so two
interleaved transactions on one drive read each other's value, as on the real mailbox.
"""

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

from edcon.edrive.com_modbus import (
    PNU_MAILBOX_EXEC_DONE,
    PNU_MAILBOX_EXEC_ERROR,
    PNU_MAILBOX_EXEC_READ,
    PNU_MAILBOX_EXEC_WRITE,
    REG_PNU_MAILBOX_DATA,
    REG_PNU_MAILBOX_DATA_LEN,
    REG_PNU_MAILBOX_EXEC,
    REG_PNU_MAILBOX_PNU,
    ComModbus,
)

from applied_motion.backends import edcon_mailbox


class _FakeMailboxClient:
    def __init__(self, busy_polls: int = 0, fail: bool = False):
        self.busy_polls = busy_polls
        self.fail = fail
        self.regs: dict[int, int] = {}
        self.written: dict[int, list[int]] = {}
        self._remaining = 0
        self._result: list[int] = []

    def write_register(self, address: int, value: int) -> None:
        self.regs[address] = value
        if address == REG_PNU_MAILBOX_EXEC and value in (PNU_MAILBOX_EXEC_READ, PNU_MAILBOX_EXEC_WRITE):
            self._remaining = self.busy_polls

    def close(self) -> None:  # ComModbus.__del__ closes its client
        pass

    def write_registers(self, address: int, values: list[int]) -> None:
        self.written[self.regs.get(REG_PNU_MAILBOX_PNU, -1)] = list(values)

    def read_holding_registers(self, address: int, count: int) -> SimpleNamespace:
        if address == REG_PNU_MAILBOX_EXEC:
            if self._remaining > 0:
                self._remaining -= 1
                return SimpleNamespace(registers=[self.regs[REG_PNU_MAILBOX_EXEC]])
            if self.fail:
                return SimpleNamespace(registers=[PNU_MAILBOX_EXEC_ERROR])
            pnu = self.regs.get(REG_PNU_MAILBOX_PNU, 0)
            self._result = [pnu & 0xFFFF, 0]  # the "value" of a PNU is its own number, as a 4-byte int
            return SimpleNamespace(registers=[PNU_MAILBOX_EXEC_DONE])
        if address == REG_PNU_MAILBOX_DATA_LEN:
            return SimpleNamespace(registers=[4])
        if address == REG_PNU_MAILBOX_DATA:
            return SimpleNamespace(registers=list(self._result[:count]))
        raise AssertionError(f"unexpected read at {address}")


def _make_com(client: _FakeMailboxClient) -> ComModbus:
    com = object.__new__(ComModbus)
    com.modbus_client = client
    com.lock = threading.Lock()
    return com


def _value(data: bytes | None) -> int | None:
    return None if data is None else int.from_bytes(data[:4], "little")


class TestPollingRead:
    def test_stock_edcon_read_gives_up_while_the_drive_is_busy(self):
        """Documents the problem: edcon checks Exec once, so a drive that needs a few more cycles reads as None."""
        com = _make_com(_FakeMailboxClient(busy_polls=2))
        assert ComModbus.read_pnu_raw(com, 11724) is None

    def test_read_waits_for_the_drive_to_finish(self):
        com = _make_com(_FakeMailboxClient(busy_polls=5))
        edcon_mailbox.install(com)
        assert _value(com.read_pnu_raw(11724)) == 11724

    def test_read_returns_none_on_mailbox_error(self):
        com = _make_com(_FakeMailboxClient(fail=True))
        edcon_mailbox.install(com)
        assert com.read_pnu_raw(11724) is None

    def test_read_returns_none_after_timeout(self):
        com = _make_com(_FakeMailboxClient(busy_polls=10**9))
        edcon_mailbox.install(com, timeout_s=0.05)
        assert com.read_pnu_raw(11724) is None


class TestSerialisation:
    def test_concurrent_readers_each_get_their_own_pnu(self):
        """Two threads reading different PNUs on one drive never receive each other's value."""
        com = _make_com(_FakeMailboxClient(busy_polls=3))
        edcon_mailbox.install(com)
        wrong: list[tuple[int, int | None]] = []

        def reader(pnu: int) -> None:
            for _ in range(200):
                got = _value(com.read_pnu_raw(pnu))
                if got != pnu:
                    wrong.append((pnu, got))

        threads = [threading.Thread(target=reader, args=(pnu,)) for pnu in (834, 11070)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert wrong == []


class TestPollingWrite:
    def test_write_waits_for_the_drive_and_sends_the_data(self):
        client = _FakeMailboxClient(busy_polls=4)
        com = _make_com(client)
        edcon_mailbox.install(com)
        assert com.write_pnu_raw(11153, value=(50).to_bytes(4, "little")) is True
        assert client.written[11153] == [50, 0]

    def test_write_returns_false_on_mailbox_error(self):
        com = _make_com(_FakeMailboxClient(fail=True))
        edcon_mailbox.install(com)
        assert com.write_pnu_raw(11153, value=b"\x00\x00\x00\x00") is False


class TestInstall:
    def test_install_is_idempotent(self):
        com = _make_com(_FakeMailboxClient())
        first = edcon_mailbox.install(com)
        read = com.read_pnu_raw
        assert edcon_mailbox.install(com) is first
        assert com.read_pnu_raw is read

    def test_edcon_axis_installs_the_mailbox_before_reading_pnus(self, axis_mock):
        """EdconAxis.__init__ reads six PNUs; the mailbox must be in place on its connection by then."""
        assert isinstance(axis_mock._mock_com.mailbox_lock, type(threading.Lock()))
        assert not isinstance(axis_mock._mock_com.read_pnu_raw, MagicMock)
