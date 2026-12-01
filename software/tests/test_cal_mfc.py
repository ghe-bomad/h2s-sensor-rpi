import pytest

from cal_fakes import FakeInstrument
from h2s_calibration.mfc import FlexiFlow, MfcError, MfcReading


def test_set_flow_writes_setpoint():
    inst = FakeInstrument()
    FlexiFlow("p", 3, inst).set_flow(2.0)
    assert inst.written[-1] == (206, 2.0)


def test_read_collects_all_values():
    inst = FakeInstrument(values={(206, None): 2.0, (205, None): 1.98, (205, 2): 3.1,
                                  (205, 3): 1.02, (142, None): 22.5})
    assert FlexiFlow("p", 3, inst).read() == MfcReading(2.0, 1.98, 3.1, 1.02, 22.5)


def test_select_air_checks_the_fluid_name():
    inst = FakeInstrument(fluids=["N2", "CO2", " air "])
    mfc = FlexiFlow("p", 3, inst)
    mfc.select_air()
    assert inst.written[-1] == (24, 2)
    assert mfc.fluid_name() == "air"


def test_select_air_fails_when_no_fluid_is_air():
    inst = FakeInstrument(fluids=["N2", "CO2"])
    with pytest.raises(MfcError, match="N2, CO2"):
        FlexiFlow("p", 3, inst).select_air()


def test_none_or_exception_raises_mfc_error():
    with pytest.raises(MfcError):
        FlexiFlow("p", 3, FakeInstrument()).read()          # values missing -> None
    with pytest.raises(MfcError):
        FlexiFlow("p", 3, FakeInstrument(fail=True)).set_flow(1.0)
    assert issubclass(MfcError, OSError)
