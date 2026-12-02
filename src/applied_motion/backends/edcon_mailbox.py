"""Serialised, polling access to a CMMT drive's single parameter (PNU) mailbox.

A drive has one parameter mailbox (holding registers 500-504, data from 510). A PNU read or write is several Modbus
requests; edcon's ``ComModbus.read_pnu_raw`` / ``write_pnu_raw`` take ``com.lock`` per group of requests and check
the Exec register once:

- If the drive has not finished when Exec is checked, edcon logs an error and returns ``None`` / ``False``, although
  the drive would have answered a few milliseconds later.
- Two threads using the mailbox of one drive (e.g. a torque monitor and a status read) can interleave between those
  groups and receive each other's data.

``install(com)`` replaces both methods on one ``ComModbus`` with versions that hold a per-connection mailbox lock for
the whole transaction and poll Exec until it reports done or an error, or ``timeout_s`` passes. The cyclic I/O thread
only takes ``com.lock`` per request, so it keeps running between the requests of a mailbox transaction.
"""

from __future__ import annotations

import logging
import threading
import time

from edcon.edrive.com_modbus import (
    PNU_MAILBOX_EXEC_DONE,
    PNU_MAILBOX_EXEC_ERROR,
    PNU_MAILBOX_EXEC_READ,
    PNU_MAILBOX_EXEC_WRITE,
    REG_PNU_MAILBOX_DATA,
    REG_PNU_MAILBOX_DATA_LEN,
    REG_PNU_MAILBOX_EXEC,
    REG_PNU_MAILBOX_NUM_ELEMENTS,
    REG_PNU_MAILBOX_PNU,
    REG_PNU_MAILBOX_SUBINDEX,
    ComModbus,
)

logger = logging.getLogger(__name__)

MAILBOX_TIMEOUT_S = 0.5
# edcon defines the error code as 3. Some CMMT firmware has been observed to report 4; both end the poll.
_EXEC_ERRORS = (PNU_MAILBOX_EXEC_ERROR, 4)


def _wait_exec(com: ComModbus, timeout_s: float) -> int:
    """Poll the Exec register until done / error or the timeout; return the last status read."""
    t0 = time.monotonic()
    while True:
        with com.lock:
            status = com.modbus_client.read_holding_registers(address=REG_PNU_MAILBOX_EXEC, count=1).registers[0]
        if status == PNU_MAILBOX_EXEC_DONE or status in _EXEC_ERRORS or time.monotonic() - t0 > timeout_s:
            return status
        # no sleep: each poll is a network round trip, and a sleep on Windows lasts at least ~15 ms


def install(com: ComModbus, timeout_s: float = MAILBOX_TIMEOUT_S) -> threading.Lock:
    """Give one connection a mailbox lock and polling PNU reads / writes.

    Idempotent: a connection that already has a mailbox lock keeps it.

    Args:
        com: The drive connection.
        timeout_s: Longest time to wait for the drive to finish one transaction.

    Returns:
        The connection's mailbox lock (also available as ``com.mailbox_lock``).
    """
    existing = getattr(com, "mailbox_lock", None)
    if isinstance(existing, type(threading.Lock())):
        return existing
    mailbox_lock = threading.Lock()

    def read_pnu_raw(pnu: int, subindex: int = 0, num_elements: int = 1) -> bytes | None:
        with mailbox_lock:
            client = com.modbus_client
            with com.lock:
                client.write_register(REG_PNU_MAILBOX_PNU, pnu)
                client.write_register(REG_PNU_MAILBOX_SUBINDEX, subindex)
                client.write_register(REG_PNU_MAILBOX_NUM_ELEMENTS, num_elements)
                client.write_register(REG_PNU_MAILBOX_EXEC, PNU_MAILBOX_EXEC_READ)
            status = _wait_exec(com, timeout_s)
            if status != PNU_MAILBOX_EXEC_DONE:
                logger.error("Error reading PNU %s, status: %s", pnu, status)
                return None
            with com.lock:
                length = client.read_holding_registers(address=REG_PNU_MAILBOX_DATA_LEN, count=1).registers[0]
                regs = client.read_holding_registers(address=REG_PNU_MAILBOX_DATA, count=int((length + 1) / 2))
            return b"".join(reg.to_bytes(2, "little") for reg in regs.registers)

    def write_pnu_raw(pnu: int, subindex: int = 0, num_elements: int = 1, value: bytes = b"\x00") -> bool:
        with mailbox_lock:
            client = com.modbus_client
            words = [int.from_bytes(value[i : i + 2], "little") for i in range(0, len(value), 2)]
            with com.lock:
                client.write_register(REG_PNU_MAILBOX_PNU, pnu)
                client.write_register(REG_PNU_MAILBOX_SUBINDEX, subindex)
                client.write_register(REG_PNU_MAILBOX_NUM_ELEMENTS, num_elements)
                client.write_register(REG_PNU_MAILBOX_DATA_LEN, len(value))
                client.write_registers(REG_PNU_MAILBOX_DATA, words)
                client.write_register(REG_PNU_MAILBOX_EXEC, PNU_MAILBOX_EXEC_WRITE)
            status = _wait_exec(com, timeout_s)
            if status != PNU_MAILBOX_EXEC_DONE:
                logger.error("Error writing PNU %s, status: %s", pnu, status)
                return False
            return True

    # Instance attributes shadow the class methods for this connection only (edcon has no hook for this).
    setattr(com, "read_pnu_raw", read_pnu_raw)  # noqa: B010
    setattr(com, "write_pnu_raw", write_pnu_raw)  # noqa: B010
    setattr(com, "mailbox_lock", mailbox_lock)  # noqa: B010
    return mailbox_lock
