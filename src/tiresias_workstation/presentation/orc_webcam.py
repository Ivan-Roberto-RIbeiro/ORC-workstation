"""Provide synchronized webcam (.mp4) capture and timeline-scrubbed playback.

Uses a lightweight :class:`QPainter` frame surface backed by :class:`QVideoSink`
instead of ``QVideoWidget`` so no native Direct3D child window handle (HWND) is
created inside scroll areas or stacked widgets (preventing Windows Qt6 RHI
compositor freezes). All :mod:`PySide6.QtMultimedia` objects are created lazily
only when the user explicitly starts a camera preview or loads a video file.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import tempfile
import time

from PySide6.QtCore import QCameraPermission, QCoreApplication, QRectF, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from tiresias_workstation.adapters.atomic_file import atomic_destination


_LOG = logging.getLogger("orc.webcam")
LOG_PATH = Path(tempfile.gettempdir()) / "orc_webcam.log"


def _enable_file_log() -> None:
    """Write webcam diagnostics to ``orc_webcam.log`` in the temp folder (idempotent)."""
    if any(isinstance(h, logging.FileHandler) and h.baseFilename == str(LOG_PATH) for h in _LOG.handlers):
        return
    try:
        handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    _LOG.addHandler(handler)
    _LOG.setLevel(logging.INFO)


class _VideoFrameCanvas(QWidget):
    """Render QImage frames received from QVideoSink without creating a native HWND.

    Frames are displayed mirrored horizontally (live preview and Dashboard playback);
    the frames themselves and the recorded files are not modified.
    """

    FRAME_INTERVAL_S = 1.0 / 15.0
    MAX_FRAME_WIDTH = 640

    def __init__(self, placeholder: str, parent: QWidget | None = None) -> None:
        """Initialize an empty dark video frame canvas."""
        super().__init__(parent)
        self._last_frame_at = 0.0
        self._placeholder = placeholder
        self._image: QImage | None = None
        self.setMinimumSize(240, 136)
        self.setMaximumHeight(190)

    def offer_frame(self, frame) -> None:
        """Show ``frame`` if it is due, converting at most ~15 frames/s at a reduced size.

        Converting every full-resolution frame on the GUI thread freezes the window
        with 1080p/4K cameras, so late frames are dropped and kept small.
        """
        now = time.monotonic()
        if now - self._last_frame_at < self.FRAME_INTERVAL_S or not frame.isValid():
            return
        self._last_frame_at = now
        image = frame.toImage()
        if image.isNull():
            return
        if image.width() > self.MAX_FRAME_WIDTH:
            image = image.scaledToWidth(self.MAX_FRAME_WIDTH, Qt.TransformationMode.FastTransformation)
        self.set_frame_image(image)

    def set_frame_image(self, image: QImage | None) -> None:
        """Update the displayed frame and schedule a lightweight repaint."""
        self._image = image
        self.update()

    def set_placeholder(self, text: str) -> None:
        """Update placeholder message when no video frame is active."""
        self._placeholder = text
        self._image = None
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        """Draw the dark video viewport and either the current frame or placeholder text."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(QColor("#27272a"), 1))
        painter.setBrush(QColor("#18181b"))
        painter.drawRoundedRect(rect, 6, 6)

        if self._image is not None and not self._image.isNull():
            scaled = self._image.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            x = (self.width() - scaled.width()) * 0.5
            y = (self.height() - scaled.height()) * 0.5
            # Selfie view: flip at paint time only, so the recorded .mp4 keeps the camera orientation
            # and no extra frame copy is made. The canvas is centered, so flipping about it keeps x.
            painter.translate(self.width(), 0)
            painter.scale(-1.0, 1.0)
            painter.drawImage(QRectF(x, y, scaled.width(), scaled.height()), scaled)
        else:
            painter.setPen(QColor("#a1a1aa"))
            painter.drawText(
                rect.adjusted(10, 10, -10, -10),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._placeholder,
            )


class OrcWebcamRecorder(QFrame):
    """Manage live webcam preview and synchronized .mp4 recording alongside ORC takes.

    Signals:
        status_changed(str): Emitted whenever camera or recording status text updates.
        video_saved(str): Emitted with the saved ``.mp4`` file path after a take is saved.
    """

    status_changed = Signal(str)
    video_saved = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        """Construct an idle webcam recorder panel without probing hardware."""
        super().__init__(parent)
        self.setObjectName("deviceCard")
        self._devices: list = []
        self._camera = None
        self._session = None
        self._recorder = None
        self._sink = None
        self._temp_dir = Path(tempfile.mkdtemp(prefix="orc_webcam_"))
        self._current_temp_mp4: Path | None = None
        self._last_saved_mp4: Path | None = None
        self._take_started_at = 0.0
        self._is_recording_video = False
        # Consent is per application run: the camera never opens before the user agrees in this session.
        self._consent_given = False
        # Incremented per preview request so a late permission callback or timeout cannot start a stale one.
        self._request_id = 0
        self._attempt_id = 0
        self._candidate_index = -1
        self._candidates: list = []
        self._attempt_device = None
        self._failures: list = []
        # True only after the camera delivered a frame; recording needs a live preview.
        self._preview_ready = False
        _enable_file_log()
        self._build_ui()

    def _build_ui(self) -> None:
        """Assemble the camera controls and 16:9 live preview canvas."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        title = QLabel("📷 Webcam Sincronizada (.mp4 + .mat)")
        title.setObjectName("selectedPrescriptionTitle")
        top_bar.addWidget(title)

        self.camera_combo = QComboBox()
        self.camera_combo.setMinimumWidth(200)
        self.camera_combo.addItem("Clique em 'Listar Câmeras' ou 'Ligar Preview'", None)
        top_bar.addWidget(self.camera_combo, 1)

        self.refresh_btn = QPushButton("Listar Câmeras")
        self.preview_btn = QPushButton("▶ Ligar Preview")
        self.preview_btn.setCheckable(True)
        top_bar.addWidget(self.refresh_btn)
        top_bar.addWidget(self.preview_btn)

        self.sync_checkbox = QCheckBox("Gravar vídeo .MP4 junto com Gravar WAV/.mat")
        self.sync_checkbox.setChecked(True)
        top_bar.addWidget(self.sync_checkbox)
        layout.addLayout(top_bar)

        body_row = QHBoxLayout()
        body_row.setSpacing(12)

        self.video_canvas = _VideoFrameCanvas("Webcam desligada\nClique em '▶ Ligar Preview'")
        body_row.addWidget(self.video_canvas, 2)

        info_col = QVBoxLayout()
        info_col.setSpacing(6)
        self.status_label = QLabel("● Webcam desligada (nenhuma câmera aberta em segundo plano).")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("dictionaryDescLabel")
        info_col.addWidget(self.status_label)

        help_lbl = QLabel(
            "Como funciona a sincronia:\n"
            "• Com o Preview ligado e a opção acima marcada, clicar em 'Gravar WAV' dispara o vídeo .MP4 no exato instante t = 0,000 s dos sensores.\n"
            "• Ao clicar em 'Salvar (.mat / WAV)…', o vídeo é salvo automaticamente com o mesmo nome (ex.: sessao_orc_...mp4) na mesma pasta.\n"
            "• No 'Dashboard ML', o vídeo abre sincronizado com o mouse na linha do tempo."
        )
        help_lbl.setWordWrap(True)
        help_lbl.setObjectName("pageSubtitle")
        info_col.addWidget(help_lbl)
        info_col.addStretch()
        body_row.addLayout(info_col, 3)

        layout.addLayout(body_row)

        self.refresh_btn.clicked.connect(self.refresh_cameras)
        self.preview_btn.toggled.connect(self._toggle_preview)
        self.camera_combo.currentIndexChanged.connect(self._on_camera_selection_changed)

    @property
    def sync_enabled(self) -> bool:
        """Return whether synchronized video recording is requested."""
        return self.sync_checkbox.isChecked()

    def latest_video_path(self) -> Path | None:
        """Return the most recent saved or temporary ``.mp4`` file if it exists."""
        if self._last_saved_mp4 and self._last_saved_mp4.exists() and self._last_saved_mp4.stat().st_size > 0:
            return self._last_saved_mp4
        if self._current_temp_mp4 and self._current_temp_mp4.exists() and self._current_temp_mp4.stat().st_size > 0:
            return self._current_temp_mp4
        return None

    @Slot()
    def refresh_cameras(self) -> int:
        """Enumerate system video inputs on demand and populate the selector."""
        try:
            from PySide6.QtMultimedia import QMediaDevices

            self._devices = list(QMediaDevices.videoInputs())
        except Exception as error:
            self._set_status(f"Erro ao consultar câmeras do sistema: {error}")
            return 0

        self.camera_combo.blockSignals(True)
        self.camera_combo.clear()
        for idx, dev in enumerate(self._devices):
            desc = dev.description() or f"Webcam {idx + 1}"
            self.camera_combo.addItem(desc, idx)
        preferred = self._preferred_device_index()
        if preferred is not None:
            self.camera_combo.setCurrentIndex(preferred)
        self.camera_combo.blockSignals(False)
        _LOG.info("devices: %s", [d.description() for d in self._devices])

        if not self._devices:
            self.camera_combo.addItem("Nenhuma webcam detectada no Windows", None)
            self._set_status("● Nenhuma webcam encontrada. Verifique a conexão USB ou permissões de câmera do Windows.")
            return 0

        self._set_status(f"● {len(self._devices)} câmera(s) encontrada(s). Clique em '▶ Ligar Preview' para visualizar.")
        return len(self._devices)

    VIRTUAL_CAMERA_MARKERS = ("droidcam", "obs", "virtual", "epoccam", "iriun", "manycam", "snap camera")

    def _preferred_device_index(self) -> int | None:
        """Return the index of the first camera that does not look virtual, or ``None`` if all do."""
        for idx, dev in enumerate(self._devices):
            name = dev.description().lower()
            if not any(marker in name for marker in self.VIRTUAL_CAMERA_MARKERS):
                return idx
        return None

    @Slot(bool)
    def _toggle_preview(self, enabled: bool) -> None:
        """Start or stop the live camera preview upon explicit user toggle."""
        try:
            self._toggle_preview_unsafe(enabled)
        except Exception as error:
            _LOG.exception("toggle failed")
            self._release_camera()
            self._reset_preview_button(f"● Erro ao ligar a webcam: {type(error).__name__}: {error}")

    def _toggle_preview_unsafe(self, enabled: bool) -> None:
        """Implement :meth:`_toggle_preview`; may raise, which the caller reports."""
        _LOG.info("toggle preview -> %s", enabled)
        if not enabled:
            self.stop_take()
            self._release_camera()
            self.video_canvas.set_placeholder("Webcam desligada\nClique em '▶ Ligar Preview'")
            self.preview_btn.setText("▶ Ligar Preview")
            self._set_status("● Webcam desligada.")
            return

        if not self._confirm_camera_use():
            self._reset_preview_button("● Acesso à webcam não autorizado. Nenhuma câmera foi aberta.")
            return

        self._request_id += 1
        request = self._request_id
        permission = QCameraPermission()
        try:
            status = QCoreApplication.instance().checkPermission(permission)
        except Exception:
            _LOG.exception("checkPermission failed")
            status = Qt.PermissionStatus.Undetermined
        _LOG.info("camera permission status: %s", status)
        if status == Qt.PermissionStatus.Granted:
            self._start_preview()
        elif status == Qt.PermissionStatus.Denied:
            self._reset_preview_button(
                "● O Windows bloqueou a câmera para este aplicativo. Abra Configurações → Privacidade e "
                "segurança → Câmera e permita o acesso de aplicativos para desktop."
            )
        else:
            self._set_status("● Aguardando a resposta do Windows ao pedido de permissão da câmera…")
            # The OS prompt is asynchronous and on Windows its callback may never arrive, so a timeout
            # still tries the camera: the backend itself reports a refusal as a camera error.
            try:
                QCoreApplication.instance().requestPermission(
                    permission, self, lambda perm, rid=request: self._on_os_permission(perm, rid))
            except Exception:
                _LOG.exception("requestPermission failed")
            QTimer.singleShot(4000, lambda rid=request: self._permission_timeout(rid))

    def _confirm_camera_use(self) -> bool:
        """Ask the user, once per application run, before any camera hardware is touched.

        Returns:
            ``True`` if the user agreed in this run; the answer is not persisted to disk.
        """
        if self._consent_given:
            return True
        answer = QMessageBox.question(
            self,
            "Autorizar acesso à webcam",
            "A ORC Workstation quer usar a webcam para gravar um vídeo .mp4 sincronizado com os sensores.\n\n"
            "O vídeo fica somente neste computador, na mesma pasta do arquivo .mat salvo. "
            "Depois desta confirmação o Windows ainda pode pedir a sua permissão.\n\n"
            "Permitir o acesso à webcam?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        self._consent_given = answer == QMessageBox.StandardButton.Yes
        return self._consent_given

    def _permission_timeout(self, request_id: int) -> None:
        """Try the camera when Windows never answered the permission request."""
        if request_id != self._request_id or not self.preview_btn.isChecked() or self._camera is not None:
            return
        self._set_status("● O Windows não respondeu ao pedido; tentando abrir a câmera mesmo assim…")
        self._start_preview()

    def _on_os_permission(self, permission, request_id: int) -> None:
        """Continue or abort the preview after the Windows camera-permission answer."""
        if request_id != self._request_id or not self.preview_btn.isChecked() or self._camera is not None:
            return
        if QCoreApplication.instance().checkPermission(permission) == Qt.PermissionStatus.Granted:
            self._start_preview()
        else:
            self._reset_preview_button("● Permissão de câmera negada pelo Windows. A gravação segue só com os sensores.")

    def _reset_preview_button(self, message: str) -> None:
        """Return the preview toggle to its off state without re-triggering the toggle slot."""
        self.preview_btn.blockSignals(True)
        self.preview_btn.setChecked(False)
        self.preview_btn.blockSignals(False)
        self.preview_btn.setText("▶ Ligar Preview")
        self._set_status(message)

    def _start_preview(self) -> None:
        """Enumerate cameras if needed and open the selected one after permission was granted."""
        if not self._devices and self.refresh_cameras() == 0:
            self._reset_preview_button(self.status_label.text())
            return
        if self._open_selected_camera():
            self.preview_btn.setText("■ Desligar Preview")
        else:
            self._reset_preview_button(self.status_label.text())

    @Slot(int)
    def _on_camera_selection_changed(self, _index: int) -> None:
        """Switch the active camera if preview is currently running."""
        if self.preview_btn.isChecked() and not self._is_recording_video:
            self._open_selected_camera()

    # Resolutions tried first, in order; most webcams (including VGA ones) expose at least one of them.
    PREFERRED_SIZES = ((1280, 720), (640, 480), (800, 600), (960, 540), (1920, 1080), (352, 288), (320, 240))
    FIRST_FRAME_TIMEOUT_MS = 3000

    def _format_candidates(self, device) -> list:
        """Return camera formats to try, best first, ending with ``None`` for the driver default.

        Formats under 10 fps are skipped; duplicates of the same size and pixel format collapse.
        """
        seen: set = set()
        formats = []
        for fmt in device.videoFormats():
            size = fmt.resolution()
            key = (size.width(), size.height(), fmt.pixelFormat())
            if key in seen or fmt.maxFrameRate() < 10:
                continue
            seen.add(key)
            formats.append(fmt)

        def rank(fmt) -> tuple:
            size = (fmt.resolution().width(), fmt.resolution().height())
            if size in self.PREFERRED_SIZES:
                return self.PREFERRED_SIZES.index(size), -fmt.maxFrameRate()
            return len(self.PREFERRED_SIZES), abs(size[0] * size[1] - 640 * 480)

        # Capped so a camera that shows nothing fails in well under half a minute.
        return sorted(formats, key=rank)[:5] + [None]

    def _open_selected_camera(self) -> bool:
        """Start trying camera formats for the chosen device until one delivers a frame.

        The attempt is asynchronous: each candidate gets ``FIRST_FRAME_TIMEOUT_MS`` to show a
        frame, and a camera error moves on to the next one. The final status names every
        format that failed, so a refusal is diagnosable instead of silent.

        Returns:
            ``True`` if an attempt was started.
        """
        self._release_camera()
        idx = self.camera_combo.currentData()
        if not self._devices:
            return False
        device = self._devices[int(idx) if idx is not None and 0 <= idx < len(self._devices) else 0]
        try:
            self._attempt_device = device
            self._candidates = self._format_candidates(device)
        except Exception as error:
            self._set_status(f"Erro ao consultar os formatos da câmera: {error}")
            return False
        self._attempt_id += 1
        self._candidate_index = -1
        self._failures = []
        self._try_next_format(self._attempt_id)
        return True

    @staticmethod
    def _describe_format(fmt) -> str:
        """Return a short label such as ``640x480 @30`` or ``padrão do driver``."""
        if fmt is None:
            return "padrão do driver"
        size = fmt.resolution()
        return f"{size.width()}x{size.height()} @{fmt.maxFrameRate():.0f}"

    def _try_next_format(self, attempt: int) -> None:
        """Open the next candidate format, or give up and report every failure."""
        from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaFormat, QMediaRecorder, QVideoSink

        if attempt != self._attempt_id or not self.preview_btn.isChecked():
            return
        self._teardown_camera_objects()
        self._candidate_index += 1
        if self._candidate_index >= len(self._candidates):
            detail = "; ".join(self._failures) or "nenhum formato disponível"
            self._reset_preview_button(
                f"● Não foi possível abrir a câmera. Tentativas: {detail}. Feche outros programas que usam a "
                "webcam (Teams, Zoom, Câmera do Windows) e tente de novo.")
            return
        fmt = self._candidates[self._candidate_index]
        label = self._describe_format(fmt)
        index = self._candidate_index
        _LOG.info("trying format %s (%d/%d) on %s", label, index + 1, len(self._candidates),
                  self._attempt_device.description())
        try:
            self._camera = QCamera(self._attempt_device, self)
            if fmt is not None:
                self._camera.setCameraFormat(fmt)
            self._session = QMediaCaptureSession(self)
            self._sink = QVideoSink(self)
            self._sink.videoFrameChanged.connect(lambda frame, a=attempt: self._on_video_frame(frame, a))
            self._session.setCamera(self._camera)
            self._session.setVideoSink(self._sink)
            self._recorder = QMediaRecorder(self)
            media = QMediaFormat()
            media.setFileFormat(QMediaFormat.FileFormat.MPEG4)
            media.setVideoCodec(QMediaFormat.VideoCodec.H264)
            self._recorder.setMediaFormat(media)
            self._recorder.setQuality(QMediaRecorder.Quality.HighQuality)
            self._session.setRecorder(self._recorder)
            self._recorder.errorOccurred.connect(self._on_recorder_error)
            self._camera.errorOccurred.connect(lambda _e, text, a=attempt, i=index: self._on_camera_error(a, i, text))
            self._camera.start()
        except Exception as error:
            self._failures.append(f"{label}: {error}")
            QTimer.singleShot(0, lambda a=attempt: self._try_next_format(a))
            return
        self._set_status(
            f"● Abrindo a câmera: {label} (tentativa {index + 1} de {len(self._candidates)})…")
        QTimer.singleShot(self.FIRST_FRAME_TIMEOUT_MS, lambda a=attempt, i=index: self._candidate_timeout(a, i))

    def _candidate_timeout(self, attempt: int, index: int) -> None:
        """Move on when the current format produced no frame in time."""
        if attempt != self._attempt_id or index != self._candidate_index or self._preview_ready:
            return
        self._failures.append(f"{self._describe_format(self._candidates[index])}: sem imagem em "
                              f"{self.FIRST_FRAME_TIMEOUT_MS / 1000:.0f} s")
        self._try_next_format(attempt)

    def _on_video_frame(self, frame, attempt: int) -> None:
        """Confirm the preview on the first frame of the current attempt, then show frames throttled."""
        if attempt != self._attempt_id:
            return
        if not self._preview_ready:
            self._preview_ready = True
            device = self._attempt_device.description() if self._attempt_device is not None else "câmera"
            used = self._describe_format(self._candidates[self._candidate_index])
            self._set_status(f"🟢 Preview ativo: {device} · {used} (pronta para gravar .MP4 sincronizado).")
        self.video_canvas.offer_frame(frame)

    def _on_camera_error(self, attempt: int, index: int, error_string: str) -> None:
        """Try the next format on a camera error before the first frame, otherwise switch the preview off."""
        if attempt != self._attempt_id or index != self._candidate_index:
            return
        text = error_string or "falha desconhecida"
        if not self._preview_ready:
            self._failures.append(f"{self._describe_format(self._candidates[index])}: {text}")
            QTimer.singleShot(0, lambda: self._try_next_format(attempt))
            return
        self._release_camera()
        self._reset_preview_button(f"● Erro da câmera: {text}")

    def _on_recorder_error(self, _error, error_string: str) -> None:
        """Report an encoding or file error from QMediaRecorder."""
        self._set_status(f"Aviso do gravador de vídeo: {error_string}")

    def start_take(self) -> bool:
        """Begin recording a synchronized .mp4 video take at t = 0.0 s.

        Any earlier take is dropped first, even when no video will be recorded
        now. Otherwise a sensor recording made with the preview off would later
        be saved next to the previous recording's video as if it were its own.

        Returns:
            ``True`` if video recording started, ``False`` if this sensor
            recording has no video (sync off, hidden panel or preview off).
        """
        self.discard_take()
        self._last_saved_mp4 = None
        if not self.sync_enabled or not self.isVisible():
            return False
        # Never open the camera implicitly: the user must have switched the preview on (and authorized it).
        if not self._preview_ready or self._recorder is None or not self.preview_btn.isChecked():
            self._set_status("● Vídeo não gravado: ligue o preview da webcam antes de gravar.")
            return False

        stamp = int(time.time() * 1000)
        temp_path = self._temp_dir / f"take_{stamp}.mp4"
        self._current_temp_mp4 = temp_path
        self._recorder.setOutputLocation(QUrl.fromLocalFile(str(temp_path)))
        self._recorder.record()
        self._take_started_at = time.monotonic()
        self._is_recording_video = True
        self._set_status(f"🔴 GRAVANDO VÍDEO (.MP4) sincronizado com os sensores → {temp_path.name}")
        return True

    def stop_take(self) -> Path | None:
        """Stop the active video recording and retain the temporary .mp4 for saving."""
        if self._recorder is not None and self._is_recording_video:
            try:
                self._recorder.stop()
            except Exception:
                pass
            self._is_recording_video = False
            elapsed = max(0.0, time.monotonic() - self._take_started_at)
            self._set_status(
                f"■ Vídeo pausado ({elapsed:.1f} s capturados). Clique em 'Salvar (.mat / WAV)…' para gravar o .MP4 final."
            )
        return self._current_temp_mp4

    def discard_take(self) -> None:
        """Delete any unsaved temporary .mp4 file."""
        if self._is_recording_video:
            self.stop_take()
        self._remove_current_temp()

    def save_take_alongside(self, sensor_file_path: Path) -> Path | None:
        """Copy the recorded temporary .mp4 alongside a saved ``.mat`` or ``.wav`` file.

        The temporary video is consumed by a successful copy, so one take can be
        attached to one saved recording only. The copy is skipped, keeping the
        temporary video for another destination, when the sensor file itself is
        the ``.mp4`` target or the user declines to replace an existing ``.mp4``.

        Args:
            sensor_file_path: Destination the sensor data was saved to.

        Returns:
            Path of the saved ``.mp4``, or ``None`` if nothing was copied.
        """
        if self._is_recording_video:
            self.stop_take()
        src = self._current_temp_mp4
        if src is None or not src.exists() or src.stat().st_size == 0:
            return None
        sensor_path = Path(sensor_file_path)
        dest = sensor_path.with_suffix(".mp4")
        if os.path.normcase(os.path.abspath(dest)) == os.path.normcase(os.path.abspath(sensor_path)):
            self._set_status("Vídeo não salvo: o arquivo de dados já usa a extensão .mp4. "
                             "Salve como .mat ou .wav para guardar o vídeo junto.")
            return None
        if dest.exists() and not self._confirm_replace(dest):
            self._set_status(f"Vídeo mantido: {dest.name} já existe e não foi substituído.")
            return None
        try:
            # Copy beside the destination and replace it only when complete, so a
            # write error cannot truncate a video that was already there.
            with atomic_destination(dest) as temporary:
                shutil.copy2(src, temporary)
        except OSError as error:
            self._set_status(f"Não foi possível copiar o vídeo .mp4: {error}")
            return None
        self._last_saved_mp4 = dest
        self._remove_current_temp()
        self._set_status(f"💾 Vídeo sincronizado salvo: {dest.name}")
        self.video_saved.emit(str(dest))
        return dest

    def _confirm_replace(self, dest: Path) -> bool:
        """Ask before replacing an ``.mp4`` that is not this recording's video.

        Returns:
            ``True`` only on an explicit yes; the default answer is no.
        """
        answer = QMessageBox.question(
            self, "Substituir vídeo?",
            f"Já existe um arquivo de vídeo chamado {dest.name} nesta pasta.\n"
            "Substituir pelo vídeo desta gravação?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _remove_current_temp(self) -> None:
        """Delete the temporary take and forget it, ignoring files already gone."""
        if self._current_temp_mp4 is not None:
            try:
                self._current_temp_mp4.unlink(missing_ok=True)
            except OSError:
                pass
        self._current_temp_mp4 = None

    def _teardown_camera_objects(self) -> None:
        """Stop and schedule deletion of the camera, session, sink and recorder objects."""
        if self._recorder is not None:
            try:
                self._recorder.stop()
            except Exception:
                pass
            self._recorder.deleteLater()
            self._recorder = None
        if self._camera is not None:
            try:
                self._camera.stop()
            except Exception:
                pass
            self._camera.deleteLater()
            self._camera = None
        if self._sink is not None:
            self._sink.deleteLater()
            self._sink = None
        if self._session is not None:
            self._session.deleteLater()
            self._session = None

    def _release_camera(self) -> None:
        """Cancel any attempt and release all QtMultimedia camera objects."""
        self._is_recording_video = False
        self._preview_ready = False
        # Invalidates pending timers and signals of the attempt being cancelled.
        self._attempt_id += 1
        self._teardown_camera_objects()

    def shutdown(self) -> None:
        """Release camera hardware and clean temporary directory on window close."""
        self._release_camera()
        self.discard_take()
        try:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
        except OSError:
            pass

    def _set_status(self, message: str) -> None:
        """Update status label and emit status_changed."""
        _LOG.info("status: %s", message)
        self.status_label.setText(message)
        self.status_changed.emit(message)


class OrcWebcamPlayer(QFrame):
    """Display and scrub a synchronized ``.mp4`` video aligned to the ML timeline.

    Uses :class:`_VideoFrameCanvas` + lazy :class:`QMediaPlayer` / :class:`QVideoSink`
    so opening the Dashboard never initializes Windows Media Foundation or Direct3D
    until an ``.mp4`` file is actually loaded.

    Signals:
        time_scrubbed(float): Video time in seconds after the user drags the slider.
        position_changed(float): Video time in seconds on every player position update,
            including playback; the Dashboard uses it to move the timeline cursor.
        video_changed(bool): Emitted after a video is loaded (``True``) or cleared
            (``False``).
    """

    time_scrubbed = Signal(float)
    position_changed = Signal(float)
    video_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        """Construct the lightweight video player card without initializing multimedia."""
        super().__init__(parent)
        self.setObjectName("deviceCard")
        self._video_path: Path | None = None
        self._loop_range_ms: tuple[int, int] | None = None
        self._player = None
        self._sink = None
        self._build_ui()

    def _build_ui(self) -> None:
        """Build the software video canvas, transport buttons, and timeline slider."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        title = QLabel("🎬 Vídeo")
        title.setObjectName("selectedPrescriptionTitle")
        hdr.addWidget(title)
        hdr.addStretch()
        self.open_video_btn = QPushButton("📂 Vincular .MP4…")
        hdr.addWidget(self.open_video_btn)
        layout.addLayout(hdr)

        self.video_canvas = _VideoFrameCanvas(
            "Sem vídeo .MP4 carregado\nGrave com 📷 Webcam em Gráficos ou clique em '📂 Vincular .MP4…'"
        )
        layout.addWidget(self.video_canvas, 1)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(6)
        self.play_segment_btn = QPushButton("▶ Trecho")
        self.play_all_btn = QPushButton("▶ Tudo")
        self.pause_btn = QPushButton("⏸")
        ctrl.addWidget(self.play_segment_btn)
        ctrl.addWidget(self.play_all_btn)
        ctrl.addWidget(self.pause_btn)
        self._set_transport_enabled(False)

        self.position_slider = QSlider(Qt.Orientation.Horizontal)
        self.position_slider.setRange(0, 1000)
        ctrl.addWidget(self.position_slider, 1)
        layout.addLayout(ctrl)

        self.status_label = QLabel(
            "Ao abrir um .MAT com .MP4 de mesmo nome na pasta, o vídeo carrega aqui automaticamente."
        )
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("pageSubtitle")
        layout.addWidget(self.status_label)

        self.open_video_btn.clicked.connect(self._open_video_dialog)
        self.play_segment_btn.clicked.connect(self._play_selected_range)
        self.play_all_btn.clicked.connect(self._play_full)
        self.pause_btn.clicked.connect(self.pause)
        self.position_slider.sliderMoved.connect(self._on_slider_moved)

    def _ensure_player(self) -> bool:
        """Lazily create QMediaPlayer and QVideoSink only when a video file is loaded."""
        if self._player is not None:
            return True
        try:
            from PySide6.QtMultimedia import QMediaPlayer, QVideoSink

            self._player = QMediaPlayer(self)
            self._sink = QVideoSink(self)
            self._sink.videoFrameChanged.connect(self._on_video_frame)
            self._player.setVideoSink(self._sink)
            self._player.positionChanged.connect(self._on_position_changed)
            self._player.durationChanged.connect(self._on_duration_changed)
            return True
        except Exception as error:
            self.status_label.setText(f"Não foi possível inicializar reprodutor de vídeo: {error}")
            return False

    def _on_video_frame(self, frame) -> None:
        """Render a decoded video frame onto the throttled software canvas."""
        self.video_canvas.offer_frame(frame)

    def load_video(self, path: Path) -> bool:
        """Load a ``.mp4`` file into the player and cue the first frame."""
        if not path.exists() or path.stat().st_size == 0:
            return False
        if not self._ensure_player():
            return False
        self._video_path = path
        self._loop_range_ms = None
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.pause()
        self._player.setPosition(0)
        self.status_label.setText(f"🎬 Vídeo carregado: {path.name} · Clique no gráfico para ir ao quadro exato.")
        self._set_transport_enabled(True)
        self.video_changed.emit(True)
        return True

    def _set_transport_enabled(self, enabled: bool) -> None:
        """Enable the video buttons only while there is a video to control."""
        for button in (self.play_segment_btn, self.play_all_btn, self.pause_btn):
            button.setEnabled(enabled)

    def play_from(self, t_s: float) -> None:
        """Play the loaded video from ``t_s`` seconds to the end; no-op without video."""
        if self._video_path is None or self._player is None:
            return
        self._loop_range_ms = None
        self._player.setPosition(max(0, int(round(t_s * 1000.0))))
        self._player.play()

    def has_video(self) -> bool:
        """Return whether a video file is currently loaded."""
        return self._video_path is not None

    def clear_video(self) -> None:
        """Unload any active video file without touching multimedia backends if unused."""
        if self._player is not None:
            self._player.stop()
            # Drop the source so Windows releases the file handle of the previous take.
            self._player.setSource(QUrl())
        self._video_path = None
        self._loop_range_ms = None
        self.video_canvas.set_placeholder(
            "Sem vídeo .MP4 carregado\nGrave com 📷 Webcam em Gráficos ou clique em '📂 Vincular .MP4…'"
        )
        self.status_label.setText(
            "Sem vídeo .MP4 para esta sessão (use '📂 Vincular .MP4…' ou grave com a Webcam ligada em Gráficos)."
        )
        self._set_transport_enabled(False)
        self.video_changed.emit(False)

    def seek_to_range(self, start_s: float, end_s: float) -> None:
        """Seek the video to ``start_s`` and remember ``[start_s, end_s]`` for segment playback."""
        s_ms = max(0, int(round(start_s * 1000.0)))
        e_ms = max(s_ms + 50, int(round(end_s * 1000.0)))
        self._loop_range_ms = (s_ms, e_ms)
        if self._video_path is not None and self._player is not None:
            self._player.pause()
            self._player.setPosition(s_ms)
            dur_s = max(0.0, self._player.duration() / 1000.0)
            self.status_label.setText(
                f"🎬 Quadro sincronizado em t = {start_s:.2f} s (trecho [{start_s:.2f}s–{end_s:.2f}s] de {dur_s:.1f} s)"
            )

    def seek_to_time(self, t_s: float) -> None:
        """Pause on the frame at ``t_s`` seconds and forget any segment playback range."""
        self._loop_range_ms = None
        if self._video_path is not None and self._player is not None:
            self._player.pause()
            self._player.setPosition(max(0, int(round(t_s * 1000.0))))

    @Slot()
    def pause(self) -> None:
        """Pause playback if the player is active."""
        if self._player is not None:
            self._player.pause()

    @Slot()
    def _play_selected_range(self) -> None:
        """Play the video over the active segment window ``[t_start, t_end]``."""
        if self._video_path is None or self._player is None:
            return
        if self._loop_range_ms is not None:
            self._player.setPosition(self._loop_range_ms[0])
        self._player.play()

    @Slot()
    def _play_full(self) -> None:
        """Play the entire video without stopping at the segment boundary."""
        if self._video_path is None or self._player is None:
            return
        self._loop_range_ms = None
        self._player.play()

    @Slot(int)
    def _on_position_changed(self, pos_ms: int) -> None:
        """Update the slider and pause/loop at the end of a selected event window."""
        if not self.position_slider.isSliderDown():
            self.position_slider.blockSignals(True)
            self.position_slider.setValue(pos_ms)
            self.position_slider.blockSignals(False)
        if self._loop_range_ms is not None and self._player is not None and pos_ms >= self._loop_range_ms[1]:
            self._player.pause()
            self._player.setPosition(self._loop_range_ms[0])
            return
        self.position_changed.emit(pos_ms / 1000.0)

    @Slot(int)
    def _on_duration_changed(self, duration_ms: int) -> None:
        """Adjust the scrub slider range to the video duration."""
        self.position_slider.setRange(0, max(1, duration_ms))

    @Slot(int)
    def _on_slider_moved(self, pos_ms: int) -> None:
        """Scrub the video manually and notify the timeline."""
        self._loop_range_ms = None
        if self._player is not None:
            self._player.pause()
            self._player.setPosition(pos_ms)
        t_s = pos_ms / 1000.0
        self.time_scrubbed.emit(t_s)
        if self._video_path is not None:
            self.status_label.setText(f"🎬 Vídeo em t = {t_s:.2f} s ({self._video_path.name})")

    @Slot()
    def _open_video_dialog(self) -> None:
        """Prompt the user to manually attach an ``.mp4`` file to the current dataset."""
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Vincular vídeo da Webcam (.mp4)",
            str(Path.home()),
            "Vídeo MP4 (*.mp4 *.mov *.avi)",
        )
        if chosen:
            self.load_video(Path(chosen))
