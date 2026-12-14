"""Simulated communication faults: slaves that stop answering on the bus.

A device whose RS-485 cable is cut, or that has lost power, does not answer
anything: the master waits out its timeout. A site entry can give a device a
`comm_fault` block to reproduce that:

    comm_fault:
      mode: offline            # never answers

    comm_fault:
      mode: flapping           # answers for online_s, then is silent for offline_s, repeating
      online_s: 90
      offline_s: 60
      phase_s: 30              # optional shift into the cycle, so devices do not flap together

Silence is produced by raising NoSuchSlaveException from the server context
while the server runs with ignore_missing_slaves, which makes pymodbus drop
the request without replying, exactly as a missing device would.
"""

import time
from dataclasses import dataclass
from enum import Enum

from pymodbus.datastore import ModbusServerContext
from pymodbus.exceptions import NoSuchSlaveException


class CommFaultConfigError(ValueError):
    pass


class CommFaultMode(str, Enum):
    OFFLINE = "offline"
    FLAPPING = "flapping"


@dataclass(frozen=True)
class CommFault:
    mode: CommFaultMode
    online_s: float = 0.0
    offline_s: float = 0.0
    phase_s: float = 0.0

    def is_silent(self, elapsed_s):
        """Whether the device ignores requests `elapsed_s` seconds after the server started."""
        if self.mode is CommFaultMode.OFFLINE:
            return True
        position_s = (elapsed_s + self.phase_s) % (self.online_s + self.offline_s)
        return position_s >= self.online_s

    def describe(self):
        if self.mode is CommFaultMode.OFFLINE:
            return "offline"
        return f"flapping {self.online_s:g}s on / {self.offline_s:g}s off, phase {self.phase_s:g}s"


def parse_comm_fault(raw_fault, device_label):
    """Validate one site entry's `comm_fault` block."""
    if not isinstance(raw_fault, dict):
        raise CommFaultConfigError(f"{device_label}: comm_fault must be a mapping")
    allowed_keys = {"mode", "online_s", "offline_s", "phase_s"}
    unknown_keys = set(raw_fault) - allowed_keys
    if unknown_keys:
        raise CommFaultConfigError(f"{device_label}: unknown comm_fault keys {sorted(unknown_keys)}")
    try:
        mode = CommFaultMode(raw_fault.get("mode"))
    except ValueError:
        raise CommFaultConfigError(
            f"{device_label}: comm_fault mode must be one of {[m.value for m in CommFaultMode]}"
        ) from None
    if mode is CommFaultMode.OFFLINE:
        if set(raw_fault) != {"mode"}:
            raise CommFaultConfigError(f"{device_label}: an offline comm_fault takes no timing keys")
        return CommFault(mode=mode)
    online_s = float(raw_fault.get("online_s", 0))
    offline_s = float(raw_fault.get("offline_s", 0))
    if online_s <= 0 or offline_s <= 0:
        raise CommFaultConfigError(f"{device_label}: flapping needs online_s and offline_s above 0")
    return CommFault(mode=mode, online_s=online_s, offline_s=offline_s, phase_s=float(raw_fault.get("phase_s", 0)))


class CommFaultServerContext(ModbusServerContext):
    """Server context in which faulted slaves are missing while they are silent."""

    def __init__(self, slaves, fault_by_slave, clock=time.monotonic):
        super().__init__(slaves=slaves, single=False)
        self._fault_by_slave = fault_by_slave
        self._clock = clock
        self._started_at = clock()

    def __getitem__(self, slave):
        fault = self._fault_by_slave.get(slave)
        if fault is not None and fault.is_silent(self._clock() - self._started_at):
            raise NoSuchSlaveException(f"slave {slave} is silent (simulated communication fault)")
        return super().__getitem__(slave)
