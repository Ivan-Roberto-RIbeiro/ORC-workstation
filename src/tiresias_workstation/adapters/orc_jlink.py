"""Reset the nRF5340 Audio DK through its on-board J-Link using Nordic's nrfutil.

The reset is a debug-probe operation over the DK's debug USB cable, so it needs
no firmware cooperation and also recovers a hung application. This module only
runs the external tool; it never opens serial ports or Bluetooth. Every call
blocks and must run off the Qt UI thread.
"""

from collections.abc import Callable
import json
import os
from pathlib import Path
import shutil
import subprocess

# PCA number of the nRF5340 Audio DK. The ORC gateway is an nRF5340 DK
# (PCA10095) with its own J-Link, so the probe type alone cannot tell them apart.
AUDIO_DK_BOARD = "PCA10121"
# Default Windows location of the nRF Connect SDK toolchains.
NCS_TOOLCHAINS = Path(r"C:\ncs\toolchains")
TIMEOUT_S = 30.0


def locate_nrfutil(toolchains: Path = NCS_TOOLCHAINS,
                   which: Callable[[str], str | None] = shutil.which) -> tuple[str, dict[str, str]]:
    """Find nrfutil and the environment it needs to load its ``device`` command.

    Args:
        toolchains: Directory holding the nRF Connect SDK toolchain bundles.
        which: ``PATH`` lookup, injectable for tests.

    Returns:
        Executable path and extra environment variables.

    Raises:
        RuntimeError: If neither ``PATH`` nor a toolchain provides the tool.
    """
    found = which("nrfutil")
    if found:
        return found, {}
    # The bundled launcher only sees its plugins when NRFUTIL_HOME points at them.
    plugins = sorted(toolchains.glob("*/nrfutil/home/bin/nrfutil-device.exe"),
                     key=lambda path: path.stat().st_mtime, reverse=True)
    for plugin in plugins:
        home = plugin.parent.parent
        executable = home.parent / "bin" / "nrfutil.exe"
        if executable.is_file():
            return str(executable), {"NRFUTIL_HOME": str(home)}
    raise RuntimeError("nrfutil não encontrado. Instale o toolchain do nRF Connect SDK "
                       "ou coloque o nrfutil (com o comando device) no PATH.")


class JLinkBoardReset:
    """Find the single connected Audio DK and pulse its reset pin."""

    def __init__(self, *, runner: Callable = subprocess.run,
                 locate: Callable[[], tuple[str, dict[str, str]]] = locate_nrfutil) -> None:
        """Keep the process boundary injectable; construction runs nothing.

        Args:
            runner: ``subprocess.run`` compatible callable.
            locate: Provider of the executable path and extra environment.
        """
        self._runner = runner
        self._locate = locate

    def find_audio_dk(self) -> str:
        """Return the J-Link serial number of the only connected Audio DK.

        Raises:
            RuntimeError: If the tool fails, or zero or several Audio DKs are
                connected. No board is ever guessed.
        """
        devices = []
        for line in self._run("list").splitlines():
            try:
                data = json.loads(line)["data"]
                # The final message nests the list one level deeper than info messages.
                devices = data.get("data", data).get("devices", devices)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        boards = {str(d.get("serialNumber")): (d.get("devkit") or {}).get("boardVersion")
                  for d in devices if (d.get("traits") or {}).get("jlink")}
        matches = [serial for serial, board in boards.items() if board == AUDIO_DK_BOARD]
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise RuntimeError(f"Mais de um Audio DK conectado ({', '.join(matches)}). "
                               "Deixe só um ligado pelo USB de debug.")
        seen = ", ".join(f"{serial} ({board or 'placa não identificada'})" for serial, board in boards.items())
        raise RuntimeError(f"Nenhum Audio DK ({AUDIO_DK_BOARD}) encontrado no J-Link. "
                           + (f"Detectados: {seen}." if seen else "Verifique o cabo USB de debug e se a placa está ligada."))

    def reset(self, serial: str) -> None:
        """Pulse the reset pin, restarting both cores like the board's RESET button.

        Args:
            serial: J-Link serial number returned by :meth:`find_audio_dk`.

        Raises:
            RuntimeError: If the tool is missing, fails or exceeds the timeout.
        """
        self._run("reset", "--serial-number", serial, "--reset-kind", "RESET_PIN")

    def _run(self, *arguments: str) -> str:
        """Run one ``nrfutil device`` command with a bounded wait and no console window."""
        executable, environment = self._locate()
        try:
            result = self._runner(
                [executable, "--json", "device", *arguments], capture_output=True, timeout=TIMEOUT_S,
                stdin=subprocess.DEVNULL, env={**os.environ, **environment},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"O nrfutil não respondeu em {TIMEOUT_S:.0f} s.") from error
        except OSError as error:
            raise RuntimeError(f"Não foi possível executar o nrfutil: {error}") from error
        output = result.stdout.decode("utf-8", errors="replace")
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip() or output.strip()
            raise RuntimeError(f"O nrfutil falhou (código {result.returncode}): {detail[-300:]}")
        return output
