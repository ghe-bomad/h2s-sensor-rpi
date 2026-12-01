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
