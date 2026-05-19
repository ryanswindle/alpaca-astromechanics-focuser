# Astromechanics – ASCOM Alpaca Server for the Astromechanics Canon EF Lens Controller

A FastAPI-based server implementing the **IFocuserV4** interface for the Astromechanics ASCOM Canon EF Lens Controller. Communication is over a serial port (typically a USB-to-serial adapter, e.g. `/dev/ttyUSB0`) using the simple ASCII command protocol documented in the *Astromechanics ASCOM Canon EF Lens Controller* manual.

---

## Implemented IFocuserV4 capabilities as of this driver version

| Property/Method      | Supported |
|----------------------|-----------|
| Absolute             | ✅ True (16-bit signed device range, exposed as 0..65534) |
| IsMoving             | ✅ Settle-window heuristic after each commanded move |
| MaxIncrement         | ✅ Full mapped range |
| MaxStep              | ✅ DEVICE_MAX − `zero_position` (default 57767 with zero_position=-25000) |
| Position             | ✅ Cached current commanded position, encoder units |
| StepSize             | ❌ Not implemented (no defined microns/step for Canon EF lenses) |
| TempComp             | ❌ Hardware does not support |
| TempCompAvailable    | ✅ False |
| Temperature          | ❌ Hardware does not support |
| Halt                 | ⚠️ Best-effort (re-issues `M` at the cached current position; controller has no native halt) |
| Move                 | ✅ Absolute move via `Mxxxx#` |

Aperture control is **not** exposed by this driver — IFocuserV4 has no aperture concept. On connect the driver sends `A00#` once to fully open the iris (also initializes the aperture motor); this can be disabled via `open_aperture_on_connect: false` in `config.yaml`.

---

## Configuration

Edit `config.yaml` (or mount a replacement at `/alpyca/config.yaml` inside the container):

```yaml
entity: astromechanics
server:
  host: 0.0.0.0
  port: 5030
log_level: INFO
devices:
  - entity: ASTROMECHANICS_1
    device_number: 0
    port: /dev/ttyUSB0
    baud: 38400
    timeout: 2.0
    zero_position: -25000
    calibration_settle: 10.0
    calibrate_on_connect: true
    open_aperture_on_connect: true
```

| Field | Description |
|---|---|
| `port` | Serial device path (e.g. `/dev/ttyUSB0`, `/dev/ttyS0`) |
| `baud` | Default 38400, matches the Astromechanics factory setting |
| `timeout` | Per-command serial timeout in seconds |
| `zero_position` | Large-negative device count used as the close-stop reference. The device's encoder count resets on every power cycle and only mechanical stops are known, so we command a move to this value on connect to slam the close stop and adopt it as ASCOM Position 0. Default `-25000` matches POCS. |
| `calibration_settle` | Seconds to wait after the calibration `M` command before accepting requests. The protocol has no completion ack so this is a fudge factor; size it to your lens' worst-case full-range travel. |
| `calibrate_on_connect` | If false, trust whatever `P#` returns at connect time (only safe if the lens has not been power-cycled since a prior calibration). |
| `open_aperture_on_connect` | If true (default), send `A00#` on connect to fully open the iris. |

---

## Running locally

```bash
pip install -r requirements.txt
python src/main.py
```

---

## Running via Docker

The container needs access to the serial device. On Ubuntu:

```bash
docker build -t alpaca-astromechanics-focuser .
docker run --rm \
  --device=/dev/ttyUSB0:/dev/ttyUSB0 \
  -p 5030:5030 \
  -p 32227:32227/udp \
  -v $(pwd)/config.yaml:/alpyca/config.yaml \
  alpaca-astromechanics-focuser
```

If your serial device path differs, adjust both the `--device` mapping and the `port:` field in `config.yaml` accordingly.

---

## Notes on the Astromechanics protocol

The wire protocol is three commands, all ASCII, all terminated by `#`:

- `P#` — get current focus position. Reply: `<N>#`.
- `Mxxxx#` — move to signed-integer absolute position xxxx. No reply.
- `Axx#` — set aperture (xx = stops from max-open). No reply.

Quirks the driver works around:

- **No reply to `M` or `A`.** They are unacknowledged but block the serial side until digested. We have no real "move complete" signal, so `IsMoving` reports True for a settle window after each Move().
- **Encoder count resets every power cycle.** On connect we command a large-negative absolute move to the lens's mechanical close-stop and adopt that count as ASCOM Position 0 (offset stored as `zero_position`).
- **Signed 16-bit range** (-32767..+32767) limits how far a single absolute move can reach; we expose only the post-calibration positive range to ASCOM clients.

---

## ASCOM Conformance

<!-- conformu:start -->
Last tested with **ConformU 4.3.0 (Build 49708.0503dc7)** on 2026-05-19
(`python test_conformu.py`):

| Device | Errors | Issues | Info | Status |
|--------|:------:|:------:|:----:|:------:|
| ASTROMECHANICS_1 (Focuser #0) | 1 | 0 | 78 | ✓ PASS |

_Errors may be non-zero when no hardware is attached (NotConnectedException is the expected response). **Issues == 0** indicates Alpaca protocol conformance._
<!-- conformu:end -->
