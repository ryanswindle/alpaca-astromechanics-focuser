import time
from datetime import datetime, timezone
from threading import Lock, Thread
from typing import Optional

from astromechanics import (
    AstromechanicsDevice,
    AstromechanicsError,
    DEVICE_MAX,
    DEVICE_MIN,
)
from config import DeviceConfig
from log import get_logger


logger = get_logger()


# IsMoving heuristic: the Astromechanics `M` command is unacknowledged and
# blocks the serial side until the device has digested it, so by the time
# move_to() returns there's no live "actually moving" signal. Report
# IsMoving=True for SETTLE_SECONDS after each commanded move so polling
# clients see a reasonable busy window.
_MOVE_SETTLE_SECONDS = 0.5


class FocuserDevice:
    """High-level driver for the Astromechanics Canon EF lens controller."""

    def __init__(self, device_config: DeviceConfig):
        self._config = device_config

        self.astro: Optional[AstromechanicsDevice] = None

        # Cached current device position. The Astromechanics encoder count
        # resets on every power cycle, so we establish a reference on
        # connect by slamming the close-stop (see _calibrate_zero). Once
        # calibrated, `_device_position` reflects the last commanded value
        # — P# queries are slow and only confirm what we already know.
        self._device_position: Optional[int] = None

        # Software offset: the device count we treat as ASCOM Position 0.
        # ASCOM Position = device_position - zero_position. Defaulting to
        # DEVICE_MIN means after the calibration slam the lens is at
        # ASCOM Position 0, with the full positive range available.
        self._zero_position: int = self._config.zero_position

        # Monotonic timestamp of the most recent move command, used as the
        # IsMoving busy window since the device gives no progress feedback.
        self._last_move_time: float = 0.0
        self._move_lock = Lock()

        # Connection state
        self._connected = False
        self._connecting = False
        self._connect_thread: Optional[Thread] = None

    #######################################
    # ASCOM Methods Common To All Devices #
    #######################################
    def connect(self):
        """Kick off connection in the background and return immediately.

        Homing/calibration on connect can take ~20s (two settle sleeps plus
        close-stop and initial-position moves). ASCOM Connect() must return
        promptly and let the client poll Connecting, so the blocking work runs
        in a daemon thread (mirrors the ZWO camera/filter-wheel drivers).
        """

        if self._connecting or self._connected:
            return

        self._connecting = True
        self._connect_thread = Thread(target=self._connect_worker, daemon=True)
        self._connect_thread.start()

    def _connect_worker(self):
        """Open the serial port and bring the lens controller up."""

        try:
            if self.astro is None:
                self.astro = AstromechanicsDevice(
                    self._config.port, self._config.baud, self._config.timeout
                )

            self.astro.open()

            # Probe with a `P#` query — this verifies the device is on the
            # other end and parses cleanly. The value itself is undefined
            # at power-on (encoder is uncalibrated until we slam the stop).
            current = self.astro.query_position()
            logger.debug(f"Initial uncalibrated device position: {current}")

            # Open the iris fully (A00#). The controller also uses this as
            # an aperture-motor initialization. We always do it because a
            # half-closed iris would defeat astronomy use and we don't
            # otherwise expose aperture control via IFocuserV4.
            if self._config.open_aperture_on_connect:
                logger.debug("Opening lens iris fully via A00#")
                self.astro.set_aperture(0)

            # Calibrate the close-stop on first connect: command a move to
            # `zero_position` (a large-negative count past the lens's
            # mechanical range). The lens drives to its close stop and we
            # adopt that as our reference. Subsequent ASCOM Position 0
            # corresponds to that stop.
            if self._config.calibrate_on_connect:
                logger.info(
                    f"Calibrating focus close-stop to device position "
                    f"{self._zero_position} for {self._config.entity}"
                )
                self.astro.move_to(self._zero_position)
                self._device_position = self._zero_position
                # Block briefly to let the lens finish; M is unacknowledged
                time.sleep(self._config.calibration_settle)
            else:
                # No calibration requested — trust the device's reported
                # position. Useful only if the lens has not been
                # power-cycled since a prior calibration.
                self._device_position = current

            self._connected = True
            logger.info(f"Connected to focuser {self._config.entity}")

        except Exception as e:
            logger.error(f"Connection error: {e}")
            if self.astro is not None:
                try:
                    self.astro.close()
                except Exception:
                    pass
            self._connected = False
            raise
        finally:
            self._connecting = False

    @property
    def connected(self) -> bool:
        return self._connected

    @connected.setter
    def connected(self, value: bool):
        if value and not self._connected:
            self.connect()
        elif not value and self._connected:
            self.disconnect()

    @property
    def connecting(self) -> bool:
        return self._connecting

    def disconnect(self):
        """Close the serial port."""

        if self.astro is not None:
            try:
                self.astro.close()
            except Exception as e:
                logger.warning(f"Astromechanics close failed: {e}")

        self._connected = False
        logger.info(f"Disconnected from focuser {self._config.entity}")

    @property
    def entity(self) -> str:
        return self._config.entity

    ########################
    # IFocuserV4 properties #
    ########################
    @property
    def absolute(self) -> bool:
        # The `M` command takes an absolute device position.
        return True

    @property
    def is_moving(self) -> bool:
        if self.astro is None or self._last_move_time == 0.0:
            return False
        return (time.monotonic() - self._last_move_time) < _MOVE_SETTLE_SECONDS

    @property
    def max_increment(self) -> int:
        # Single ASCOM Move() may span the whole range; the device-level
        # move_to() raises if the underlying signed-16-bit limit would be
        # violated.
        return self.max_step

    @property
    def max_step(self) -> int:
        # ASCOM Position range = [0, DEVICE_MAX - zero_position].
        # With default zero_position = DEVICE_MIN (-32767), this is 65534.
        return DEVICE_MAX - self._zero_position

    @property
    def position(self) -> int:
        if self.astro is None:
            raise RuntimeError("Not connected to focuser")
        if self._device_position is None:
            # Should not happen post-connect; fall back to a P# query.
            try:
                self._device_position = self.astro.query_position()
            except AstromechanicsError as e:
                logger.warning(f"P# query failed: {e}")
                return 0
        return self._device_position - self._zero_position

    @property
    def step_size(self) -> float:
        # Encoder count does not correspond to a defined micron count for
        # Canon EF lenses; route layer returns NotImplemented.
        raise NotImplementedError("StepSize")

    @property
    def temp_comp(self) -> bool:
        return False

    @property
    def temp_comp_available(self) -> bool:
        return False

    @property
    def temperature(self) -> float:
        raise NotImplementedError("Temperature")

    def halt(self) -> None:
        if self.astro is None:
            raise RuntimeError("Not connected to focuser")
        # The controller has no halt; the best we can do is re-issue an
        # absolute move to the cached current position. Since `M` is
        # unacknowledged we can't tell whether the lens was in mid-move
        # and the re-issue may be a no-op.
        with self._move_lock:
            if self._device_position is not None:
                self.astro.move_to(self._device_position)
                self._last_move_time = time.monotonic()

    def move(self, position: int) -> None:
        if self.astro is None:
            raise RuntimeError("Not connected to focuser")
        if position < 0 or position > self.max_step:
            raise ValueError(
                f"Position {position} out of range (0..{self.max_step})"
            )
        device_position = position + self._zero_position
        with self._move_lock:
            self.astro.move_to(device_position)
            self._device_position = device_position
            self._last_move_time = time.monotonic()
            logger.debug(
                f"Moving to ASCOM position {position} (device {device_position})"
            )

    @property
    def timestamp(self) -> str:
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
