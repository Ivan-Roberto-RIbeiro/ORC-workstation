"""Verify the DK-side sEMG filter settings and gain feedback with fake transports.

No serial port, Bluetooth adapter or user settings are touched; Qt runs offscreen.
"""

import struct
import time
import unittest
from unittest.mock import AsyncMock

from helpers.qt_app import qt_app
from tiresias_workstation.adapters.orc_protocol import (
    ORC_CONFIG_KEY, ORC_SEMG_FILTER_KEY, decode_orc_diag, decode_orc_semg_filter,
    encode_orc_semg_filter, encode_orc_sensor_config,
)
from tiresias_workstation.adapters.orc_uart import OrcUartTransport
from tiresias_workstation.application.orc_controller import OrcController
from tiresias_workstation.domain.orc import OrcSemgDkFilter, OrcSensorConfig
from tiresias_workstation.presentation.orc_semg_filter_panel import OrcSemgDkFilterPanel
from tiresias_workstation.presentation.orc_sensor_config_panel import OrcSensorConfigPanel
from tiresias_workstation.presentation.orc_status_panel import evaluate_diag

from test_orc_uart import diag_bytes


class ProtocolTests(unittest.TestCase):
    """The 6-byte payload matches uart_link.c."""

    def test_layout_and_roundtrip(self) -> None:
        config = OrcSemgDkFilter(bandpass=True, notch=False, low_hz=30, high_hz=400)
        data = encode_orc_semg_filter(config)
        self.assertEqual(data, struct.pack("<BBHH", 1, 1, 30, 400))
        self.assertEqual(decode_orc_semg_filter(data), config)
        self.assertEqual(encode_orc_semg_filter(OrcSemgDkFilter()), struct.pack("<BBHH", 1, 3, 20, 450))

    def test_rejects_bad_values(self) -> None:
        for config in (OrcSemgDkFilter(low_hz=0), OrcSemgDkFilter(low_hz=450, high_hz=450),
                       OrcSemgDkFilter(high_hz=1250)):
            with self.assertRaises(ValueError):
                encode_orc_semg_filter(config)
        for data in (b"", struct.pack("<BBHH", 2, 3, 20, 450), struct.pack("<BBHH", 1, 4, 20, 450)):
            with self.assertRaises(ValueError):
                decode_orc_semg_filter(data)

    def test_uart_adapter_maps_read_and_write(self) -> None:
        import asyncio
        transport = OrcUartTransport()
        transport._ready = True
        transport._exchange = AsyncMock(return_value=b"")
        payload = encode_orc_semg_filter(OrcSemgDkFilter())
        asyncio.run(transport.write_characteristic(ORC_SEMG_FILTER_KEY, payload, response=True))
        asyncio.run(transport.read_characteristic(ORC_SEMG_FILTER_KEY))
        self.assertEqual([c.args[0] for c in transport._exchange.await_args_list], [0x0E, 0x0D])
        self.assertEqual(transport._exchange.await_args_list[0].args[1], payload)


class FakeUart:
    """Answer configuration and filter requests like the test-mode firmware."""

    def __init__(self, *, supports_filter: bool = True, refuse: bool = False) -> None:
        self.supports_filter, self.refuse = supports_filter, refuse
        self.values = {ORC_CONFIG_KEY: encode_orc_sensor_config(OrcSensorConfig()),
                       ORC_SEMG_FILTER_KEY: encode_orc_semg_filter(OrcSemgDkFilter())}

    async def read_characteristic(self, key: str) -> bytes:
        if key == ORC_SEMG_FILTER_KEY and not self.supports_filter:
            raise NotImplementedError("Recurso não suportado por este firmware de teste UART.")
        return self.values.get(key, b"")

    async def write_characteristic(self, key: str, value: bytes, *, response: bool) -> None:
        if self.refuse:
            raise ValueError("Valor recusado pelo DK (EINVAL).")
        self.values[key] = value

    async def disconnect(self) -> None:
        return None


class ControllerTests(unittest.TestCase):
    """Applying reads back from the DK and keeps refusals visible."""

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

    def test_apply_filter_is_confirmed_by_readback(self) -> None:
        controller = self.connected(FakeUart())
        wanted = OrcSemgDkFilter(notch=False, low_hz=100)
        self.assertTrue(controller.apply_semg_filter(wanted))
        self.finish(controller)
        self.assertEqual(controller.status.semg_filter, wanted)
        self.assertEqual(controller.status.semg_filter_error, "")

    def test_old_firmware_reports_unsupported(self) -> None:
        controller = self.connected(FakeUart(supports_filter=False))
        controller.read_semg_filter()
        self.finish(controller)
        self.assertIsNone(controller.status.semg_filter)
        self.assertIn("não suportado", controller.status.semg_filter_error)

    def test_refused_writes_keep_the_reason_after_the_readback(self) -> None:
        for apply, value, field in (
                ("apply_sensor_config", OrcSensorConfig(semg_gain=2), "sensor_config_error"),
                ("apply_semg_filter", OrcSemgDkFilter(notch=False), "semg_filter_error")):
            controller = self.connected(FakeUart(refuse=True))
            getattr(controller, apply)(value)
            self.finish(controller)
            self.assertIn("recusado", getattr(controller.status, field), apply)


class PanelTests(unittest.TestCase):
    """The panels say what the DK confirmed and what is still only on screen."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = qt_app()

    def test_dk_filter_panel_shows_confirmation_and_pending_edits(self) -> None:
        panel = OrcSemgDkFilterPanel()
        state = dict(uart=True, connected=True, busy=False, confirmed=OrcSemgDkFilter(), error="")
        panel.set_state(**state)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertIn("Confirmado no DK", panel.status_label.text())
        self.assertNotIn("não aplicadas", panel.status_label.text())
        panel.notch_check.setChecked(False)
        panel.set_state(**state)
        self.assertFalse(panel.notch_check.isChecked())
        self.assertIn("não aplicadas", panel.status_label.text())
        sent = []
        panel.apply_requested.connect(sent.append)
        panel.apply_button.click()
        self.assertEqual(sent, [OrcSemgDkFilter(notch=False)])

    def test_dk_filter_panel_without_support(self) -> None:
        panel = OrcSemgDkFilterPanel()
        panel.set_state(uart=True, connected=True, busy=False, confirmed=None, error="Recurso não suportado.")
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn("grave o firmware", panel.status_label.text())

    def test_sensor_panel_warns_that_a_new_gain_is_not_applied_yet(self) -> None:
        panel = OrcSensorConfigPanel()
        state = dict(uart=True, connected=True, streaming=True, busy=False, confirmed=OrcSensorConfig(),
                     error="", operation="")
        panel.set_state(**state)
        self.assertNotIn("não aplicadas", panel.status_label.text())
        panel.semg_gain.setValue(2)
        panel.set_state(**state)
        self.assertIn("não aplicadas", panel.status_label.text())

    def test_default_gains_are_shown_in_the_panel(self) -> None:
        """LINE IN boots with +25 dB analog and 1x digital; the input limit follows the PGA."""
        self.assertEqual((OrcSensorConfig().line_pga_db, OrcSensorConfig().semg_gain), (25, 1))
        panel = OrcSensorConfigPanel()
        self.assertEqual(panel.semg_gain_db.text(), "= +0.0 dB")
        self.assertEqual(panel.line_limit.text(), "±39.8 mV")
        panel.line_pga.setValue(0)
        self.assertEqual(panel.line_limit.text(), "±707.1 mV")
        self.assertEqual(panel.draft().line_pga_db, 0)
        self.assertEqual(panel.mic_digital.maximum(), 20)

    def test_mic_gain_above_the_pdm_limit_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            OrcSensorConfig(mic_digital_db=21).validate()

    def test_status_rows_use_the_confirmed_gain(self) -> None:
        diag = decode_orc_diag(diag_bytes(pga=25, diff_peak=100, diff_sat=3))
        row = evaluate_diag(diag, 0.1, True, gain=5)[3]  # TIP - RING row
        self.assertIn("ganho digital 5×", row.detail)
        self.assertIn("PGA 25 dB", row.detail)
        self.assertIn("8.0 mV", row.state)
        self.assertIn("39.8 mV", row.state)


if __name__ == "__main__":
    unittest.main()
