# Application architecture

## Direction

The application is one Python desktop process. PySide6 provides the Qt Widgets
UI, and Bleak adapts the operating system's native BLE stack.

```text
Qt Widgets UI
      |
Application use cases
      |
Domain interfaces
      |
+----------------------+-----------------------+----------------------------+
| Tiresias BLE adapter | Prescription catalogs | Fitting + mapping adapters |
| Bleak + board GATT    | Bundled + local JSON  | pyClarity + SigmaDSP        |
+----------------------+-----------------------+----------------------------+
```

## Modules

### Presentation

Windows, dialogs, device lists, status indicators, and profile controls. The UI
emits user intent and renders application state; it does not construct BLE
packets or generate DSP parameters.

### Application

Coordinates complete operations such as scan, connect, read device information,
and apply a prescription. `PrescriptionLoader` preflights the complete format
and connected-device contract before serializing parameter writes. The Qt
controller owns scheduling and publishes progress, completion, and errors.

### Domain

Defines stable models and interfaces for devices, connection state,
prescriptions, parameter tables, and transfers. It has no dependency on Qt,
Bleak, pyClarity, or a particular board protocol.

### Adapters

- **Bleak transport:** scanning, connections, GATT reads/writes, and notifications.
- **Tiresias protocol:** UUIDs, fixed record decoding, contract compatibility,
  transaction correlation, and firmware result translation.
- **DSP contract:** fixed block and parameter names, IDs, word counts, and flags.
- **Prescription catalogs:** validate the ten immutable MVP tables and locally
  generated JSON artifacts behind one catalog interface.
- **Fitting rules:** adapt pyClarity CAMFIT or future rules such as NAL-NL2 to
  a common, hardware-independent `PrescriptionTarget`.
- **DSP mapping:** converts a selected target ear through a versioned detector
  calibration into the fixed SigmaDSP parameter contract.

## Main extension points

- `TiresiasClient`: ready-session and stable-ID parameter operations.
- `PrescriptionCatalog`: available named, precomputed parameter tables.
- `PrescriptionLoader`: applies any validated prescription independently of its
  catalog or generation source.
- `PrescriptionRule`: generates a full two-ear target from an audiogram.
- `DspPrescriptionMapper`: converts a target to board-specific parameter values.
- `GeneratedPrescriptionStore`: persists every inspectable generation stage.

The UI applies a `Prescription` without knowing whether it came from a bundled
asset, pyClarity, or another prescription engine. The same loader therefore
supports generated custom prescriptions that use the supported format and fixed
parameter contract.

For the architecture-validation MVP, `BleakDeviceTransport` owns generic BLE
and GATT mechanics while `TiresiasProtocolClient` owns the board protocol. The
Qt controller serializes use cases on its worker loop; screens receive only
domain snapshots and terminal results.

## Garbage collection and threads

Python's cycle collector runs in whichever thread allocates when a threshold is
crossed. Here that can be a BLE or ORC asyncio worker, and destroying Qt objects
from such a thread aborts the process or corrupts memory (found on 2026-12-01 as
intermittent aborts and hangs in `tests/test_orc.py`). `main.py` therefore calls
`GuiGarbageCollector.install` (`presentation/gui_garbage_collector.py`) right
after creating the `QApplication`: automatic collection is disabled and a 1 s
`QTimer` on the GUI thread collects the young generation when its threshold is
passed, plus a full collection every 30 s. Reference counting is unchanged, so
objects outside cycles are still freed immediately. Tests create the application
through `tests/helpers/qt_app.py`, which installs the same policy.

## Field diagnostics

The app runs under `pythonw` without a console. `main.py` calls
`tiresias_workstation.diagnostics.install()` first, which writes to
`%LOCALAPPDATA%\ORC-workstation`:

- `orc_diag.log`: every `tiresias_workstation` logger at INFO and above
  (operations with duration, link loss and its reason from the UART/USB
  transports, recording start and stop with the reason, rejected packets,
  uncaught exceptions), garbage collections over 100 ms, and `STALL`/`RECOVERED`
  lines with the Python stack of every thread when the GUI thread (`gui`) or an
  asyncio loop (`orc-asyncio`, `ble-asyncio`) stops beating for more than 2 s.
  Moved to `orc_diag.log.1` at start-up when larger than 5 MB.
- `orc_crash.log`: `faulthandler` output on a native crash, and a dump of all
  threads when the GUI thread does not return within 3 s even while holding the GIL.

The GUI beats from a 500 ms `QTimer`; controllers register their loops through
`diagnostics.watch_loop`, a no-op when diagnostics are not installed (tests).

## Dependency rule

Dependencies point inward: adapters depend on domain interfaces, never the
reverse. This keeps BLE hardware and external libraries replaceable in tests
and future releases.
