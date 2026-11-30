"""Exercise the J-Link reset adapter with a fake process; no probe is accessed."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from tiresias_workstation.adapters.orc_jlink import JLinkBoardReset, locate_nrfutil


def listing(*devices):
    """Build the JSON Lines that ``nrfutil --json device list`` prints.

    The envelope follows the parser in Zephyr's ``runners/nrfutil.py``.
    """
    lines = [{"type": "task_begin", "data": {}},
             {"type": "task_end", "data": {"data": {"devices": [
                 {"serialNumber": serial, "devkit": {"boardVersion": board} if board else None,
                  "traits": {"jlink": True}} for serial, board in devices]}}}]
    return "\n".join(["not json", *(json.dumps(line) for line in lines)]).encode()


class FakeRunner:
    """Record each command and answer with a prepared process result."""

    def __init__(self, stdout=b"", returncode=0, stderr=b"", error=None):
        self.commands = []
        self.options = []
        self.result = (returncode, stdout, stderr)
        self.error = error

    def __call__(self, command, **options):
        self.commands.append(command)
        self.options.append(options)
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(command, *self.result)


def board(runner):
    return JLinkBoardReset(runner=runner, locate=lambda: ("nrfutil.exe", {"NRFUTIL_HOME": "home"}))


class JLinkBoardResetTests(unittest.TestCase):
    def test_selects_the_audio_dk_and_ignores_the_gateway(self):
        runner = FakeRunner(listing(("001050000001", "PCA10095"), ("001050000002", "PCA10121")))
        self.assertEqual(board(runner).find_audio_dk(), "001050000002")
        self.assertEqual(runner.commands, [["nrfutil.exe", "--json", "device", "list"]])
        self.assertEqual(runner.options[0]["env"]["NRFUTIL_HOME"], "home")
        self.assertEqual(runner.options[0]["timeout"], 30.0)

    def test_refuses_without_exactly_one_audio_dk(self):
        cases = (((), "Nenhum Audio DK"),
                 ((("1", "PCA10095"), ("2", None)), "PCA10095"),
                 ((("1", "PCA10121"), ("2", "PCA10121")), "Mais de um Audio DK"))
        for devices, message in cases:
            with self.subTest(devices=devices):
                with self.assertRaisesRegex(RuntimeError, message):
                    board(FakeRunner(listing(*devices))).find_audio_dk()

    def test_reset_toggles_the_reset_pin_of_that_serial_only(self):
        runner = FakeRunner()
        board(runner).reset("001050000002")
        self.assertEqual(runner.commands, [[
            "nrfutil.exe", "--json", "device", "reset", "--serial-number", "001050000002",
            "--reset-kind", "RESET_PIN"]])

    def test_tool_failures_become_readable_errors(self):
        for runner, message in (
            (FakeRunner(returncode=1, stderr=b"probe is busy"), "probe is busy"),
            (FakeRunner(error=subprocess.TimeoutExpired("nrfutil", 30)), "30 s"),
            (FakeRunner(error=FileNotFoundError("gone")), "gone"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(RuntimeError, message):
                board(runner).reset("1")


class LocateNrfutilTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_prefers_path_then_the_ncs_toolchain(self):
        self.assertEqual(locate_nrfutil(self.root, which=lambda _name: "C:/bin/nrfutil.exe"),
                         ("C:/bin/nrfutil.exe", {}))
        base = self.root / "abc" / "nrfutil"
        for file in (base / "bin" / "nrfutil.exe", base / "home" / "bin" / "nrfutil-device.exe"):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"")
        self.assertEqual(locate_nrfutil(self.root, which=lambda _name: None),
                         (str(base / "bin" / "nrfutil.exe"), {"NRFUTIL_HOME": str(base / "home")}))

    def test_missing_tool_is_reported(self):
        with self.assertRaisesRegex(RuntimeError, "nrfutil"):
            locate_nrfutil(self.root, which=lambda _name: None)


if __name__ == "__main__":
    unittest.main()
