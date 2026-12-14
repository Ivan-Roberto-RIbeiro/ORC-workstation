"""Verify the sEMG RMS gate on the plot and its DK settings, with fake transports.

No serial port, Bluetooth adapter or user settings are touched; Qt runs offscreen.
"""

import asyncio
import math
import struct
import time
import unittest
from unittest.mock import AsyncMock

from helpers.qt_app import qt_app
from tiresias_workstation.adapters.orc_protocol import (
    ORC_SEMG_GATE_KEY, decode_orc_semg_gate, encode_orc_semg_gate,
)
from tiresias_workstation.adapters.orc_uart import (
    CMD_SEMG_GATE_WRITE, EVT_TELEMETRY, MAGIC, OrcUartTransport,
)
from tiresias_workstation.adapters.orc_usb import encode_frame
from tiresias_workstation.application.orc_controller import OrcController
from tiresias_workstation.application.orc_semg_filter import rms_gate
from tiresias_workstation.domain.orc import OrcSemgDkGate
from tiresias_workstation.presentation.orc_semg_filter_panel import OrcSemgDkGatePanel, OrcSemgFilterPanel

RATE = 1000  # 100 ms window and hold = 100 samples each


def square(amplitude: float, count: int) -> tuple[float, ...]:
    """Alternating samples whose RMS equals ``amplitude``."""
    return tuple(amplitude if i % 2 else -amplitude for i in range(count))


class GateTests(unittest.TestCase):
    """The gate follows the same rule as semg_gate_step in the firmware."""

    def test_noise_below_the_threshold_becomes_zero(self) -> None:
        self.assertEqual(rms_gate(square(100, 500), RATE, 200), (0.0,) * 500)

    def test_isolated_peak_does_not_open_the_gate(self) -> None:
        samples = (0.0,) * 150 + (600.0,) + (0.0,) * 150
        self.assertEqual(set(rms_gate(samples, RATE, 200)), {0.0})

    def test_burst_opens_when_the_window_rms_crosses_and_holds_afterwards(self) -> None:
        samples = square(100, 200) + square(500, 300) + square(100, 400)
        output = rms_gate(samples, RATE, 200)
        # (100 - n) * 100^2 + n * 500^2 > 100 * 200^2 first holds at n = 13.
        opened = 200 + 12
        self.assertEqual(set(output[:opened]), {0.0})
        self.assertEqual(output[opened:500], samples[opened:500])
        # After the burst the RMS stays above for 87 samples, then the 100 ms hold runs.
        closed = 500 + 87 + 100
        self.assertEqual(output[500:closed], samples[500:closed])
        self.assertEqual(set(output[closed:]), {0.0})

    def test_gaps_are_kept_and_restart_the_window(self) -> None:
        samples = square(500, 200) + (math.nan,) * 5 + square(100, 200)
        output = rms_gate(samples, RATE, 200)
        self.assertTrue(all(math.isnan(value) for value in output[200:205]))
        self.assertEqual(set(output[205:]), {0.0})
        self.assertEqual(rms_gate((), RATE, 200), ())

    def test_rejects_a_non_positive_threshold(self) -> None:
        with self.assertRaises(ValueError):
            rms_gate(square(1, 10), RATE, 0)


class PlotPanelTests(unittest.TestCase):
    """The plot gate has its own switch and works without SciPy."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = qt_app()

    def test_off_by_default_then_gates_and_names_the_threshold(self) -> None:
        panel = OrcSemgFilterPanel()
        self.assertFalse(panel.gate_check.isChecked())
        self.assertEqual(panel.gate_threshold.value(), 220)
        samples = square(100, 300)
        self.assertIs(panel.process(samples, RATE)[0], samples)
        panel.gate_check.setChecked(True)
        values, suffix = panel.process(samples, RATE)
        self.assertEqual(set(values), {0.0})
        self.assertEqual(suffix, " · gate RMS 220")


class ProtocolTests(unittest.TestCase):
    """The 4-byte payload matches uart_link.c."""

    def test_layout_roundtrip_and_rejections(self) -> None:
        config = OrcSemgDkGate(enabled=True, threshold=3000)
        data = encode_orc_semg_gate(config)
        self.assertEqual(data, struct.pack("<BBH", 1, 1, 3000))
        self.assertEqual(decode_orc_semg_gate(data), config)
        self.assertEqual(encode_orc_semg_gate(OrcSemgDkGate()), struct.pack("<BBH", 1, 0, 3520))
        for bad in (OrcSemgDkGate(threshold=0), OrcSemgDkGate(threshold=32768)):
            with self.assertRaises(ValueError):
                encode_orc_semg_gate(bad)
        for data in (b"", struct.pack("<BBH", 2, 0, 100), struct.pack("<BBH", 1, 2, 100)):
            with self.assertRaises(ValueError):
                decode_orc_semg_gate(data)

    def test_uart_adapter_maps_read_and_write(self) -> None:
        transport = OrcUartTransport()
        transport._ready = True
        transport._exchange = AsyncMock(return_value=b"")
        payload = encode_orc_semg_gate(OrcSemgDkGate())
        asyncio.run(transport.write_characteristic(ORC_SEMG_GATE_KEY, payload, response=True))
        asyncio.run(transport.read_characteristic(ORC_SEMG_GATE_KEY))
        self.assertEqual([c.args[0] for c in transport._exchange.await_args_list], [0x10, 0x0F])


class FakeUart:
    """Keep the gate like the test-mode firmware, or lack it like an older one."""

    def __init__(self, *, supported: bool = True) -> None:
        self.supported = supported
        self.value = encode_orc_semg_gate(OrcSemgDkGate())

    async def read_characteristic(self, key: str) -> bytes:
        if not self.supported:
            raise NotImplementedError("Recurso não suportado por este firmware de teste UART.")
        return self.value

    async def write_characteristic(self, key: str, value: bytes, *, response: bool) -> None:
        self.value = value

    async def disconnect(self) -> None:
        return None


class ResponseRoutingTests(unittest.IsolatedAsyncioTestCase):
    """The gate write response (0x10 | 0x80) shares its kind with telemetry events."""

    async def test_gate_confirmation_resolves_the_request_and_telemetry_still_flows(self) -> None:
        transport = OrcUartTransport()
        packets: list[bytes] = []
        transport._callback = packets.append
        transport._ready = True
        future = asyncio.get_running_loop().create_future()
        transport._pending[7] = (CMD_SEMG_GATE_WRITE | 0x80, future)
        confirmed = encode_orc_semg_gate(OrcSemgDkGate(True, 3520))
        transport._batch.extend(encode_frame(EVT_TELEMETRY, 0, b"telemetry", MAGIC))
        transport._batch.extend(encode_frame(CMD_SEMG_GATE_WRITE | 0x80, 7, bytes(2) + confirmed, MAGIC))
        transport._drain(transport._io_epoch)
        self.assertTrue(future.done())
        self.assertEqual(future.result(), confirmed)
        self.assertEqual(packets, [b"telemetry"])


class ControllerTests(unittest.TestCase):
    """Applying reads back from the DK; older firmware is reported."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = qt_app()

    def connected(self, transport: FakeUart) -> OrcController:
        controller = OrcController()
        self.addCleanup(controller.shutdown)
        controller.set_receiver("uart")
        controller._transport = transport
        controller._connected = True
        return controller

    def finish(self, controller: OrcController) -> None:
        deadline = time.monotonic() + 5
        while controller.status.busy and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(controller.status.busy)

    def test_apply_is_confirmed_by_readback(self) -> None:
        controller = self.connected(FakeUart())
        wanted = OrcSemgDkGate(enabled=True, threshold=2500)
        self.assertTrue(controller.apply_semg_gate(wanted))
        self.finish(controller)
        self.assertEqual(controller.status.semg_gate, wanted)
        self.assertEqual(controller.status.semg_gate_error, "")

    def test_old_firmware_reports_unsupported(self) -> None:
        controller = self.connected(FakeUart(supported=False))
        controller.read_semg_gate()
        self.finish(controller)
        self.assertIsNone(controller.status.semg_gate)
        self.assertIn("não suportado", controller.status.semg_gate_error)


class DkPanelTests(unittest.TestCase):
    """The DK panel states what was confirmed and the PCM12 equivalence."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = qt_app()

    def test_confirmation_pending_edits_and_apply(self) -> None:
        panel = OrcSemgDkGatePanel()
        state = dict(uart=True, connected=True, busy=False, confirmed=OrcSemgDkGate(), error="")
        panel.set_state(**state)
        self.assertIn("Confirmado no DK · gate desligado", panel.status_label.text())
        panel.enabled_check.setChecked(True)
        panel.set_state(**state)
        self.assertIn("não aplicadas", panel.status_label.text())
        self.assertIn("220 em PCM12", panel.equivalence.text())
        sent = []
        panel.apply_requested.connect(sent.append)
        panel.apply_button.click()
        self.assertEqual(sent, [OrcSemgDkGate(enabled=True)])

    def test_without_support(self) -> None:
        panel = OrcSemgDkGatePanel()
        panel.set_state(uart=True, connected=True, busy=False, confirmed=None, error="x")
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn("grave o firmware", panel.status_label.text())


if __name__ == "__main__":
    unittest.main()
