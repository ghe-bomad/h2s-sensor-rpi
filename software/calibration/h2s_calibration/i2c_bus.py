"""smbus2-like I2C bus over an MCP2221A USB adapter, so h2s_reader runs on a Mac.

h2s_reader only needs five calls. Register reads write the register address
without a stop and read back after a repeated start, like SMBus does.
"""

from __future__ import annotations

from functools import wraps


def _as_oserror(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except OSError:
            raise
        except Exception as exc:  # EasyMCP2221 raises its own exception types
            raise OSError(f"I2C error: {exc}") from exc
    return call


class Mcp2221Bus:
    def __init__(self, device):
        self._dev = device

    @classmethod
    def open(cls) -> "Mcp2221Bus":
        """First MCP2221A found on USB, I2C at 100 kHz."""
        import EasyMCP2221  # lazy: only needed on real hardware
        dev = EasyMCP2221.Device()
        dev.I2C_speed(100_000)
        return cls(dev)

    @_as_oserror
    def read_byte(self, addr: int) -> int:
        return self._dev.I2C_read(addr, 1)[0]

    @_as_oserror
    def read_byte_data(self, addr: int, reg: int) -> int:
        return self._read_reg(addr, reg, 1)[0]

    @_as_oserror
    def write_byte_data(self, addr: int, reg: int, value: int) -> None:
        self._dev.I2C_write(addr, [reg, value])

    @_as_oserror
    def read_i2c_block_data(self, addr: int, reg: int, length: int) -> list[int]:
        return self._read_reg(addr, reg, length)

    @_as_oserror
    def write_i2c_block_data(self, addr: int, reg: int, data) -> None:
        self._dev.I2C_write(addr, [reg, *data])

    def _read_reg(self, addr: int, reg: int, length: int) -> list[int]:
        self._dev.I2C_write(addr, [reg], kind="nonstop")
        return list(self._dev.I2C_read(addr, length, kind="restart"))
