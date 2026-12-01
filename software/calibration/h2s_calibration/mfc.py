"""Bronkhorst FLEXI-FLOW (FF-A20K) driver over the propar protocol (USB-C service port).

Based on software/calibration/flexi_flow.py. Flows are in ln/min (0 degC, 1 atm).
"""

from __future__ import annotations

from dataclasses import dataclass

SETPOINT = 206      # fSetpoint, ln/min
MEASURE = 205       # fMeasure; channel 2 inlet pressure, channel 3 outlet pressure (bar a)
FLUID_SET = 24      # fluid index
FLUID_NAME = 25     # name of the selected fluid
TEMPERATURE = 142   # device temperature, degC
MAX_FLUIDS = 8


class MfcError(OSError):
    """The MFC did not answer or refused a command."""


@dataclass(frozen=True)
class MfcReading:
    setpoint_lnpm: float
    flow_lnpm: float
    p_in_bara: float
    p_out_bara: float
    temp_c: float


class FlexiFlow:
    def __init__(self, port: str, address: int, instrument=None):
        self.port, self.address = port, address
        if instrument is None:
            import propar  # lazy: package bronkhorst-propar, only needed on real hardware
            instrument = propar.instrument(port, address)
        self._dev = instrument

    def _read(self, dde: int, channel: int | None = None):
        try:
            value = self._dev.readParameter(dde, channel)
        except Exception as exc:
            raise MfcError(f"MFC {self.port}: reading parameter {dde} failed: {exc}") from exc
        if value is None:
            raise MfcError(f"MFC {self.port}: no answer for parameter {dde}")
        return value

    def _write(self, dde: int, value) -> None:
        try:
            ok = self._dev.writeParameter(dde, value)
        except Exception as exc:
            raise MfcError(f"MFC {self.port}: writing parameter {dde} failed: {exc}") from exc
        if ok is False:
            raise MfcError(f"MFC {self.port}: parameter {dde} was not accepted")

    def set_flow(self, lnpm: float) -> None:
        self._write(SETPOINT, float(lnpm))

    def read(self) -> MfcReading:
        return MfcReading(
            setpoint_lnpm=float(self._read(SETPOINT)),
            flow_lnpm=float(self._read(MEASURE)),
            p_in_bara=float(self._read(MEASURE, 2)),
            p_out_bara=float(self._read(MEASURE, 3)),
            temp_c=float(self._read(TEMPERATURE)),
        )

    def fluid_name(self) -> str:
        return str(self._read(FLUID_NAME)).strip()

    def select_air(self) -> None:
        """Select the fluid named "Air". The index differs between instruments,
        so walk the fluid table and check the name."""
        seen = []
        for index in range(MAX_FLUIDS):
            self._write(FLUID_SET, index)
            try:
                name = self.fluid_name()
            except MfcError:
                break   # past the last fluid
            if name.lower() == "air":
                return
            seen.append(name)
        raise MfcError(f"MFC {self.port}: no fluid named Air (found: {', '.join(seen)})")

    def close(self) -> None:
        master = getattr(self._dev, "master", None)
        stop = getattr(master, "stop", None)
        if callable(stop):
            try:
                stop()
            except Exception:
                pass
