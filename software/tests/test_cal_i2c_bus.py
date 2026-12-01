import pytest

from cal_fakes import FakeMcp
from h2s_calibration.i2c_bus import Mcp2221Bus
from h2s_reader import config
from h2s_reader.h2s_sensor import H2SSensor


def test_write_byte_data_sends_register_and_value():
    mcp = FakeMcp()
    Mcp2221Bus(mcp).write_byte_data(0x48, 0x10, 0x03)
    assert mcp.writes == [(0x48, [0x10, 0x03], "regular")]


def test_read_byte_data_uses_repeated_start():
    mcp = FakeMcp(regs={(0x48, 0x00): [0x01]})
    assert Mcp2221Bus(mcp).read_byte_data(0x48, 0x00) == 0x01
    assert mcp.writes == [(0x48, [0x00], "nonstop")]
    assert mcp.reads == [(0x48, 1, "restart")]


def test_block_read_and_write():
    mcp = FakeMcp(regs={(0x49, 0x00): [0x10, 0xB9]})
    bus = Mcp2221Bus(mcp)
    bus.write_i2c_block_data(0x49, 0x01, [0xC3, 0x83])
    assert bus.read_i2c_block_data(0x49, 0x00, 2) == [0x10, 0xB9]
    assert (0x49, [0x01, 0xC3, 0x83], "regular") in mcp.writes


def test_read_byte():
    mcp = FakeMcp()
    assert Mcp2221Bus(mcp).read_byte(0x48) == 0
    assert mcp.reads == [(0x48, 1, "regular")]


class AdsMcp(FakeMcp):
    """The ADS1115 returns a conversion that depends on the channel last configured."""

    def __init__(self, by_config):
        super().__init__(regs={(config.LMP91002_ADDR, config.REG_STATUS): [0x01]})
        self.by_config = by_config

    def on_write(self, addr, reg, data):
        if addr == config.ADS1115_ADDR and reg == 0x01:
            word = (data[0] << 8) | data[1]
            if word in self.by_config:
                self.regs[(addr, 0x00)] = self.by_config[word]


def test_reader_runs_unchanged_on_the_bus():
    mcp = AdsMcp({config.ADS_CONF_AIN0: [0x10, 0xB9], config.ADS_CONF_AIN2: [0x33, 0x90]})
    sensor = H2SSensor(Mcp2221Bus(mcp))
    sensor.configure()
    r = sensor.read()
    assert r.temp_c == pytest.approx(25.0, abs=0.1)
    assert r.i_we_uA == pytest.approx(5.018, abs=0.01)


def test_device_errors_become_oserror():
    bus = Mcp2221Bus(FakeMcp(fail=True))
    for call in (lambda: bus.read_byte(0x48), lambda: bus.read_byte_data(0x48, 0),
                 lambda: bus.write_byte_data(0x48, 0, 1),
                 lambda: bus.read_i2c_block_data(0x49, 0, 2),
                 lambda: bus.write_i2c_block_data(0x49, 1, [0, 0])):
        with pytest.raises(OSError):
            call()
