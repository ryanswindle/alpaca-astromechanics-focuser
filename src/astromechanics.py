"""
Astromechanics Canon EF lens controller serial protocol module.

Implements the simple ASCII command protocol from the Astromechanics ASCOM
Canon EF Lens Controller manual (Sept 2018). Three commands:

  P#         Get current focus position.  Reply: "<N>#"
  Mxxxx#    Move focus to signed-integer absolute position xxxx.  No reply.
  Axx#      Set aperture (xx = stops from max-open). No reply.

Notes / quirks worth knowing:

- The device position is a signed 16-bit integer (-32768..+32767). The
  internal encoder count resets on every power cycle, so the only way to
  establish a known reference is to slam against the mechanical close-stop
  by issuing a large-negative absolute move on connect (POCS uses -25000).

- M commands are unacknowledged but block the serial side until the device
  has digested the command. Position queries (`P#`) are reportedly slow,
  so the higher-level driver caches the commanded position and reads
  back only on demand.

- `A00#` is "iris fully open" (offset 0 from max-open) and also initializes
  the aperture motor. We send it on connect so the lens starts in a
  predictable optical state for astronomy use, even though this driver
  doesn't otherwise expose aperture control via IFocuserV4.
"""

import threading
import time
from typing import Optional

import serial

from log import get_logger


logger = get_logger()


# Signed 16-bit absolute-position range, per Huntsman POCS observation
# (`_max_move = 32767`).
DEVICE_MIN = -32767
DEVICE_MAX = 32767


class AstromechanicsError(RuntimeError):
    """Raised for errors talking to the Astromechanics lens controller."""


class AstromechanicsDevice:
    """Low-level driver for the Astromechanics Canon EF lens controller."""

    def __init__(self, port: str, baud: int = 38400, timeout: float = 2.0):
        self._port = port
        self._baud = baud
        self._timeout = timeout

        self._serial: Optional[serial.Serial] = None
        self._tx_lock = threading.Lock()

    #################
    # Connection    #
    #################
    def open(self) -> None:
        """Open the serial port."""

        if self._serial is not None:
            return

        self._serial = serial.Serial(
            self._port,
            self._baud,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=self._timeout,
        )
        logger.debug(f"Opened {self._port} at {self._baud} baud")

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception as e:
                logger.warning(f"Serial close failed: {e}")
            self._serial = None

    @property
    def is_open(self) -> bool:
        return self._serial is not None and self._serial.is_open

    #################
    # Command I/O   #
    #################
    def _write(self, command: str) -> None:
        """Write a command terminated by '#'."""
        data = (command + "#").encode("ascii")
        logger.debug(f"TX: {data!r}")
        self._serial.write(data)
        self._serial.flush()

    def _read_reply(self) -> str:
        """Read bytes until a '#' terminator (or timeout). Strip the '#'."""
        chunks = bytearray()
        deadline = time.monotonic() + self._timeout
        while time.monotonic() < deadline:
            b = self._serial.read(1)
            if not b:
                continue
            chunks += b
            if b == b"#":
                line = chunks.decode("ascii", errors="replace").rstrip("#")
                logger.debug(f"RX: {line!r}")
                return line
        raise AstromechanicsError("Timed out waiting for '#'-terminated reply")

    ##################
    # Public API     #
    ##################
    def query_position(self) -> int:
        """Send `P#` and return the current device position as an int.

        Reply format is "<N>#" where N is a (possibly signed) decimal
        integer in the device's encoder count.
        """

        if not self.is_open:
            raise AstromechanicsError("Serial port is not open")
        with self._tx_lock:
            self._write("P")
            reply = self._read_reply()
        try:
            return int(reply.strip())
        except ValueError:
            raise AstromechanicsError(f"Unparseable P reply: {reply!r}")

    def move_to(self, device_position: int) -> None:
        """Send `M<device_position>#`. No reply expected.

        `device_position` must fit in the device's signed 16-bit range —
        callers are responsible for clamping or chaining multiple moves
        if a desired delta exceeds DEVICE_MAX - DEVICE_MIN.
        """

        if not self.is_open:
            raise AstromechanicsError("Serial port is not open")
        if device_position < DEVICE_MIN or device_position > DEVICE_MAX:
            raise AstromechanicsError(
                f"Device position {device_position} outside signed 16-bit range "
                f"({DEVICE_MIN}..{DEVICE_MAX})"
            )
        with self._tx_lock:
            self._write(f"M{int(device_position):d}")

    def set_aperture(self, offset: int) -> None:
        """Send `A<offset>#`. No reply expected.

        `offset` is the difference between the desired aperture and the
        lens' wide-open value (per the API manual). A00 = fully open.
        """

        if not self.is_open:
            raise AstromechanicsError("Serial port is not open")
        if offset < 0 or offset > 99:
            raise AstromechanicsError(f"Aperture offset {offset} out of [0, 99]")
        with self._tx_lock:
            self._write(f"A{int(offset):02d}")
