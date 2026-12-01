"""Hardware doubles for the calibration run tests (no hardware needed)."""

from __future__ import annotations


class FakeMcp:
    """Stands in for EasyMCP2221.Device: records I2C_write and I2C_read calls.

    `regs` maps (addr, reg) to the bytes a register read returns. The register
    is the first byte of the last write to that address."""

    def __init__(self, regs=None, fail=False):
        self.regs = dict(regs or {})
        self.fail = fail
        self.writes: list[tuple[int, list[int], str]] = []
        self.reads: list[tuple[int, int, str]] = []
        self._reg: dict[int, int] = {}

    def I2C_write(self, addr, data, kind="regular", timeout_ms=20):
        if self.fail:
            raise RuntimeError("I2C bus error")
        data = list(data)
        self.writes.append((addr, data, kind))
        if data:
            self._reg[addr] = data[0]
            if len(data) > 1:   # a register write also updates the register value
                self.regs[(addr, data[0])] = data[1:]
                self.on_write(addr, data[0], data[1:])

    def on_write(self, addr, reg, data):
        """Hook for tests that need the device to react to a write."""

    def I2C_read(self, addr, size=1, kind="regular", timeout_ms=20):
        if self.fail:
            raise RuntimeError("I2C bus error")
        self.reads.append((addr, size, kind))
        value = self.regs.get((addr, self._reg.get(addr)), [0] * size)
        return bytes(list(value)[:size])


class FakeInstrument:
    """Stands in for propar.instrument. `values` maps (dde, channel) to what
    readParameter returns; `fluids` lists the fluid names by index (DDE 24 selects,
    DDE 25 reads the name). With `fail`, every call raises."""

    def __init__(self, values=None, fluids=("Air",), fail=False):
        self.values = dict(values or {})
        self.fluids = list(fluids)
        self.fail = fail
        self.written: list[tuple[int, object]] = []
        self.fluid_index = 0

    def readParameter(self, dde_nr, channel=None):
        if self.fail:
            raise RuntimeError("no answer")
        if dde_nr == 25:
            return self.fluids[self.fluid_index] if self.fluid_index < len(self.fluids) else None
        return self.values.get((dde_nr, channel))

    def writeParameter(self, dde_nr, data, channel=None):
        if self.fail:
            raise RuntimeError("no answer")
        self.written.append((dde_nr, data))
        if dde_nr == 24:
            self.fluid_index = data
        if dde_nr == 206:
            self.values[(206, None)] = data
        return True


from datetime import datetime, timedelta, timezone  # noqa: E402

from h2s_calibration.mfc import MfcError, MfcReading  # noqa: E402
from h2s_reader.h2s_sensor import Reading  # noqa: E402


class FakeClock:
    START = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)

    def __init__(self):
        self.elapsed = 0.0

    def now(self):
        return self.START + timedelta(seconds=self.elapsed)

    def monotonic(self):
        return 1000.0 + self.elapsed

    def sleep(self, s):
        if s > 0:
            self.elapsed += s


class FakeMfc:
    """Measured flow equals the setpoint, plus `leak` when the setpoint is 0.
    `fail_read_from`: reads raise MfcError from that clock time on.
    `fail_set`: set_flow raises MfcError for these setpoints.
    `interrupt_zero`: the first set_flow(0) raises KeyboardInterrupt this many times."""

    def __init__(self, name, clock, leak=0.0, fail_read_from=None, fail_set=(), interrupt_zero=0,
                 fail_next_sets=0, on_set=None):
        self.name, self.clock = name, clock
        self.setpoint = 0.0
        self.setpoints: list[float] = []
        self.leak = leak
        self.fail_read_from = fail_read_from
        self.fail_set = set(fail_set)
        self.interrupt_zero = interrupt_zero
        self.reads = 0
        self.fail_next_sets = fail_next_sets
        self.on_set = on_set

    def set_flow(self, q):
        if self.on_set:
            self.on_set(q)
        if self.fail_next_sets > 0:
            self.fail_next_sets -= 1
            raise MfcError(f"{self.name} timeout")
        if q == 0 and self.interrupt_zero > 0:
            self.interrupt_zero -= 1
            raise KeyboardInterrupt
        if q in self.fail_set or (self.fail_read_from is not None
                                  and self.clock.elapsed >= self.fail_read_from):
            raise MfcError(f"{self.name} not answering")
        self.setpoint = q
        self.setpoints.append(q)

    def select_air(self):
        pass

    def fluid_name(self):
        return "Air"

    def close(self):
        pass

    def read(self):
        self.reads += 1
        if self.fail_read_from is not None and self.clock.elapsed >= self.fail_read_from:
            raise MfcError(f"{self.name} not answering")
        flow = self.setpoint if self.setpoint else self.leak
        return MfcReading(self.setpoint, flow, 3.0, 1.02, 22.0)


class FakeSensor:
    """`current(t)` gives the cell current at clock time t; `fail_at` is a set of
    read numbers (0-based) that raise OSError."""

    def __init__(self, clock, current=lambda t: 5.0, fail_at=()):
        self.clock, self.current, self.fail_at = clock, current, set(fail_at)
        self.n = 0

    def read(self, average=1):
        n, self.n = self.n, self.n + 1
        if n in self.fail_at:
            raise OSError("I2C error")
        i = self.current(self.clock.elapsed)
        return Reading(ppm=i * 10, i_we_uA=i, vout_v=0.5, temp_c=22.0, r_ntc_ohm=10000.0)
