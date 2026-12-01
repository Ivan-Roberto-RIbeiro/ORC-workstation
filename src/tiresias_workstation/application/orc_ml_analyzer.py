"""Analyze synchronized ORC recordings, segment events, and train/export ML models.

This module belongs to the application layer and operates purely on NumPy/SciPy
arrays and domain snapshots without importing PySide6. It reads ``.mat`` files
produced by :class:`OrcCapture`, extracts time- and frequency-domain biomedical
features across Microphone, sEMG, and 3D IMU channels, projects feature clusters
via 2D PCA, evaluates lightweight classifiers with leave-one-out validation,
and exports ready-to-use datasets for Python (``.csv``), MATLAB (``.mat``), and
embedded C firmware on the nRF5340 (``.h``).
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime
import json
import math
import os
from pathlib import Path

import numpy as np

from tiresias_workstation.domain.orc import IMU_RATE_HZ, MIC_RATE_HZ, SEMG_RATE_HZ, OrcSnapshot

# Standard biomedical event classes and their visual hex colors.
CLASS_COLORS: dict[str, str] = {
    "Deglutição": "#16a34a",
    "Fala": "#2563eb",
    "Tosse": "#dc2626",
    "Contração sEMG": "#0d9488",
    "Movimento IMU": "#9333ea",
    "Repouso": "#64748b",
}

DEFAULT_CLASSES: tuple[str, ...] = tuple(CLASS_COLORS.keys())

# Leave-one-out needs enough held-in samples per class to be more than noise.
MIN_SAMPLES_PER_CLASS = 5


@dataclass(frozen=True)
class FeatureSpec:
    """Describe one extracted biomedical feature for UI display and ML export.

    Attributes:
        key: Column identifier used in CSV, MATLAB, and C header exports.
        label: Short human-readable label for tables and bar charts.
        unit: Physical or digital measurement unit.
        sensor: Source sensor modality (``sEMG 1``, ``sEMG 2``, ``Microfone``, ``IMU 3D``).
        description: Explanation of physiological and signal-processing meaning.
    """

    key: str
    label: str
    unit: str
    sensor: str
    description: str


FEATURE_SPECS: tuple[FeatureSpec, ...] = (
    # sEMG 1 (Differential L - R)
    FeatureSpec("semg1_rms", "sEMG1 RMS", "PCM", "sEMG 1",
                "Valor eficaz (Root Mean Square): mede a potência e o recrutamento muscular ativo no canal 1 (L - R)."),
    FeatureSpec("semg1_mav", "sEMG1 MAV", "PCM", "sEMG 1",
                "Média do Valor Absoluto (Mean Absolute Value): amplitude média retificada da contração muscular."),
    FeatureSpec("semg1_wl", "sEMG1 WL", "PCM/s", "sEMG 1",
                "Comprimento de Onda (Waveform Length / s): mede a complexidade combinada de amplitude e frequência do sEMG."),
    FeatureSpec("semg1_zc_hz", "sEMG1 ZC", "Hz", "sEMG 1",
                "Taxa de Cruzamentos por Zero (Zero-Crossings / s) com zona morta anti-ruído: aproxima a frequência muscular."),
    FeatureSpec("semg1_ssc_hz", "sEMG1 SSC", "Hz", "sEMG 1",
                "Mudanças de Inclinação (Slope Sign Changes / s): mede a densidade de picos de unidades motoras."),
    FeatureSpec("semg1_peak", "sEMG1 Pico", "PCM", "sEMG 1",
                "Amplitude máxima absoluta atingida pelo sEMG 1 dentro da janela."),
    FeatureSpec("semg1_mdf_hz", "sEMG1 MDF", "Hz", "sEMG 1",
                "Frequência Mediana (Median Frequency via PSD Welch): divide o espectro de potência do sEMG ao meio."),
    FeatureSpec("semg1_mnf_hz", "sEMG1 MNF", "Hz", "sEMG 1",
                "Frequência Média (Mean Power Frequency via PSD Welch): centro de gravidade espectral do sEMG 1."),
    # sEMG 2
    FeatureSpec("semg2_rms", "sEMG2 RMS", "PCM", "sEMG 2",
                "Valor eficaz (RMS) do segundo canal de sEMG (ou canal auxiliar)."),
    FeatureSpec("semg2_mav", "sEMG2 MAV", "PCM", "sEMG 2",
                "Média do valor absoluto retificado do segundo canal de sEMG."),
    FeatureSpec("semg2_wl", "sEMG2 WL", "PCM/s", "sEMG 2",
                "Comprimento de onda normalizado por segundo do segundo canal de sEMG."),
    FeatureSpec("semg2_mdf_hz", "sEMG2 MDF", "Hz", "sEMG 2",
                "Frequência mediana espectral (Hz) do segundo canal de sEMG."),
    # Microphone (CS47L63 IN2L)
    FeatureSpec("mic_rms", "Mic RMS", "PCM", "Microfone",
                "Energia acústica eficaz captada pelo microfone laríngeo/cervical."),
    FeatureSpec("mic_peak", "Mic Pico", "PCM", "Microfone",
                "Pico acústico máximo absoluto na janela (útil para cliques de deglutição e explosão de tosse)."),
    FeatureSpec("mic_zcr_hz", "Mic ZCR", "Hz", "Microfone",
                "Taxa de cruzamentos por zero acústica: diferencia sons vozeados periódicos de ruídos transitórios."),
    FeatureSpec("mic_centroid_hz", "Mic Centróide", "Hz", "Microfone",
                "Centróide Espectral (Hz): centro de massa da frequência acústica ('brilho' do som)."),
    FeatureSpec("mic_bandwidth_hz", "Mic Banda", "Hz", "Microfone",
                "Largura de Banda Espectral (Hz): dispersão das frequências acústicas em torno do centróide."),
    FeatureSpec("mic_swallow_ratio", "Mic Razão 150-800Hz", "razão", "Microfone",
                "Fração da potência acústica concentrada na banda típica de deglutição e laringe (150 a 800 Hz)."),
    # IMU 3D (BMI270 Pitch / Roll / Yaw)
    FeatureSpec("imu_pitch_mean", "Pitch Médio", "°", "IMU 3D",
                "Ângulo médio de flexão/extensão sagital do pescoço (Pitch) na janela."),
    FeatureSpec("imu_roll_mean", "Roll Médio", "°", "IMU 3D",
                "Ângulo médio de inclinação lateral do pescoço (Roll) na janela."),
    FeatureSpec("imu_yaw_mean", "Yaw Médio", "°", "IMU 3D",
                "Ângulo médio de rotação axial horizontal do pescoço (Yaw) na janela."),
    FeatureSpec("imu_pitch_ptp", "ΔPitch (Pico-a-Pico)", "°", "IMU 3D",
                "Amplitude total de movimento angular em Pitch durante o evento."),
    FeatureSpec("imu_roll_ptp", "ΔRoll (Pico-a-Pico)", "°", "IMU 3D",
                "Amplitude total de movimento angular em Roll durante o evento."),
    FeatureSpec("imu_yaw_ptp", "ΔYaw (Pico-a-Pico)", "°", "IMU 3D",
                "Amplitude total de movimento angular em Yaw durante o evento."),
    FeatureSpec("imu_ang_vel_rms", "IMU Vel. Angular RMS", "°/s", "IMU 3D",
                "Velocidade angular tridimensional eficaz (°/s) do pescoço: quantifica a intensidade cinemática."),
)

# Lookup by column key so presentation code never hard-codes positions in the feature vector.
FEATURE_INDEX: dict[str, int] = {spec.key: idx for idx, spec in enumerate(FEATURE_SPECS)}


@dataclass
class OrcLabeledSegment:
    """Represent an annotated time interval on the synchronized timeline.

    Attributes:
        start_s: Segment start timestamp in seconds.
        end_s: Segment end timestamp in seconds.
        label: Class name assigned to the interval (e.g. ``Deglutição``).
        source: Origin of the annotation (``manual``, ``auto``, ``window``, ``demo``).
    """

    start_s: float
    end_s: float
    label: str
    source: str = "manual"

    @property
    def duration_s(self) -> float:
        """Return positive segment duration in seconds."""
        return max(0.0, self.end_s - self.start_s)


@dataclass(frozen=True)
class OrcFeatureRow:
    """Hold the extracted 25-feature vector for one labeled segment.

    Attributes:
        index: 1-based row index in the current dataset table.
        label: Target class label.
        start_s: Window start time in seconds.
        end_s: Window end time in seconds.
        duration_ms: Window duration in milliseconds.
        source: Annotation origin string.
        values: Tuple of 25 float values aligned with :data:`FEATURE_SPECS`.
    """

    index: int
    label: str
    start_s: float
    end_s: float
    duration_ms: float
    source: str
    values: tuple[float, ...]


@dataclass
class OrcAnalysisDataset:
    """Contain synchronized sensor series, envelopes, and labeled segments.

    Attributes:
        name: Display name or source file basename.
        profile: Acquisition profile name (``ECO``, ``PRECISION``, ``UART_V6``, ``DEMO``).
        mic_rate_hz: Base timeline sample rate in Hz.
        semg_rate_hz: Native sEMG sample rate in Hz.
        imu_rate_hz: Native IMU polling rate in Hz.
        mic_bits: Microphone bit depth (8, 12, or 16).
        semg_bits: sEMG bit depth (12 or 16).
        t_s: 1D float64 array of timeline timestamps in seconds.
        mic: 1D float32 array of microphone PCM samples aligned to ``t_s``.
        semg_ch1: 1D float32 array of sEMG channel 1 samples aligned to ``t_s``.
        semg_ch2: 1D float32 array of sEMG channel 2 samples aligned to ``t_s``.
        pitch_deg: 1D float32 array of interpolated Pitch angles in degrees.
        roll_deg: 1D float32 array of interpolated Roll angles in degrees.
        yaw_deg: 1D float32 array of interpolated Yaw angles in degrees.
        mic_rms_env: 1D float32 sliding 50 ms RMS envelope for the microphone.
        semg1_rms_env: 1D float32 sliding 50 ms RMS envelope for sEMG channel 1.
        semg2_rms_env: 1D float32 sliding 50 ms RMS envelope for sEMG channel 2.
        imu_vel_env: 1D float32 3D angular speed envelope in degrees/second.
        segments: Mutable list of labeled time intervals.
    """

    name: str
    profile: str
    mic_rate_hz: int
    semg_rate_hz: int
    imu_rate_hz: int
    mic_bits: int
    semg_bits: int
    t_s: np.ndarray
    mic: np.ndarray
    semg_ch1: np.ndarray
    semg_ch2: np.ndarray
    pitch_deg: np.ndarray
    roll_deg: np.ndarray
    yaw_deg: np.ndarray
    mic_rms_env: np.ndarray
    semg1_rms_env: np.ndarray
    semg2_rms_env: np.ndarray
    imu_vel_env: np.ndarray
    segments: list[OrcLabeledSegment] = field(default_factory=list)

    @property
    def duration_s(self) -> float:
        """Return total recording duration in seconds."""
        if len(self.t_s) == 0:
            return 0.0
        return float(self.t_s[-1] - self.t_s[0]) + (1.0 / max(1, self.mic_rate_hz))


@dataclass(frozen=True)
class OrcMLReport:
    """Summarize classifier training, cross-validation, PCA projection, and feature ranking.

    Attributes:
        classifier_name: Human-readable classifier name.
        accuracy_percent: Cross-validated accuracy in percent (0..100).
        class_names: Ordered tuple of distinct class names present in the training set.
        confusion_matrix: 2D int array of shape ``(n_classes, n_classes)`` (rows=true, cols=pred).
        pca_coords: 2D float array of shape ``(n_samples, 2)`` with PC1 and PC2 coordinates.
        pca_variance_ratio: Tuple ``(pc1_ratio, pc2_ratio)`` of explained variance fractions.
        sample_labels: Tuple of true class labels for each sample in ``pca_coords``.
        predicted_labels: Tuple of cross-validated predicted labels for each sample.
        feature_means: 1D float array of shape ``(n_features,)`` for Z-score normalization.
        feature_stds: 1D float array of shape ``(n_features,)`` for Z-score normalization.
        class_centroids: 2D float array of shape ``(n_classes, n_features)`` in Z-score space.
    """

    classifier_name: str
    accuracy_percent: float
    class_names: tuple[str, ...]
    confusion_matrix: np.ndarray
    pca_coords: np.ndarray
    pca_variance_ratio: tuple[float, float]
    sample_labels: tuple[str, ...]
    predicted_labels: tuple[str, ...]
    feature_means: np.ndarray
    feature_stds: np.ndarray
    class_centroids: np.ndarray

    @property
    def per_class_accuracy(self) -> tuple[float, ...]:
        """Return the leave-one-out hit rate in percent for each class, in ``class_names`` order."""
        totals = self.confusion_matrix.sum(axis=1)
        hits = np.diag(self.confusion_matrix)
        return tuple(round(100.0 * float(h) / float(t), 1) if t else 0.0 for h, t in zip(hits, totals))


def _clean_nan_1d(values: np.ndarray) -> np.ndarray:
    """Replace NaN/Inf values with linear interpolation or zero fallback."""
    arr = np.asarray(values, dtype=np.float32).reshape(-1).copy()
    if len(arr) == 0:
        return arr
    finite = np.isfinite(arr)
    if np.all(finite):
        return arr
    if not np.any(finite):
        return np.zeros_like(arr)
    idx = np.arange(len(arr))
    arr[~finite] = np.interp(idx[~finite], idx[finite], arr[finite]).astype(np.float32)
    return arr


def compute_rms_envelope(signal: np.ndarray, rate_hz: int, window_ms: float = 50.0) -> np.ndarray:
    """Compute a zero-phase sliding RMS envelope using cumulative sums.

    Args:
        signal: 1D input signal array.
        rate_hz: Sampling frequency in Hz.
        window_ms: Sliding window duration in milliseconds.

    Returns:
        1D float32 array of the same length as ``signal``.
    """
    clean = _clean_nan_1d(signal)
    if len(clean) == 0:
        return clean
    win = max(1, int(round(rate_hz * (window_ms / 1000.0))))
    sq = np.square(clean, dtype=np.float64)
    kernel = np.ones(win, dtype=np.float64) / float(win)
    mean_sq = np.convolve(sq, kernel, mode="same")
    return np.sqrt(np.maximum(0.0, mean_sq)).astype(np.float32)


def compute_imu_angular_speed(
    pitch: np.ndarray,
    roll: np.ndarray,
    yaw: np.ndarray,
    rate_hz: int,
    smooth_ms: float = 80.0,
) -> np.ndarray:
    """Compute smoothed 3D angular velocity magnitude in degrees/second.

    Args:
        pitch: 1D pitch series in degrees aligned to ``rate_hz``.
        roll: 1D roll series in degrees aligned to ``rate_hz``.
        yaw: 1D yaw series in degrees aligned to ``rate_hz``.
        rate_hz: Timeline sampling frequency in Hz.
        smooth_ms: Smoothing window in milliseconds.

    Returns:
        1D float32 array of 3D angular speed in degrees/second.
    """
    p = _clean_nan_1d(pitch)
    r = _clean_nan_1d(roll)
    y = _clean_nan_1d(yaw)
    if len(p) < 2:
        return np.zeros_like(p)
    step = max(1, int(round(rate_hz * 0.02)))
    # Angle differences take the short arc, so crossing +/-180 is not a full turn.
    dp, dr, dy = (((v[step:] - v[:-step] + 180.0) % 360.0 - 180.0) * (rate_hz / float(step))
                  for v in (p, r, y))
    speed = np.sqrt(dp * dp + dr * dr + dy * dy).astype(np.float32)
    padded = np.pad(speed, (step // 2, len(p) - len(speed) - (step // 2)), mode="edge")
    return compute_rms_envelope(padded, rate_hz, window_ms=smooth_ms)


def build_analysis_dataset(
    *,
    name: str,
    profile: str,
    mic_rate_hz: int,
    semg_rate_hz: int,
    imu_rate_hz: int,
    mic_bits: int,
    semg_bits: int,
    t_s: np.ndarray,
    mic: np.ndarray,
    semg_ch1: np.ndarray,
    semg_ch2: np.ndarray,
    pitch_deg: np.ndarray,
    roll_deg: np.ndarray,
    yaw_deg: np.ndarray,
    segments: list[OrcLabeledSegment] | None = None,
) -> OrcAnalysisDataset:
    """Normalize arrays and precompute RMS/kinematic envelopes for the dashboard."""
    n = len(mic)
    t_arr = np.asarray(t_s, dtype=np.float64).reshape(-1)
    if len(t_arr) != n:
        t_arr = np.arange(n, dtype=np.float64) / float(max(1, mic_rate_hz))

    def _fit(arr: np.ndarray) -> np.ndarray:
        flat = np.asarray(arr, dtype=np.float32).reshape(-1)
        if len(flat) == n:
            return flat
        if len(flat) == 0:
            return np.zeros(n, dtype=np.float32)
        x_old = np.linspace(0.0, 1.0, len(flat))
        x_new = np.linspace(0.0, 1.0, n)
        clean = _clean_nan_1d(flat)
        return np.interp(x_new, x_old, clean).astype(np.float32)

    mic_c = _clean_nan_1d(_fit(mic))
    semg1_c = _clean_nan_1d(_fit(semg_ch1))
    semg2_c = _clean_nan_1d(_fit(semg_ch2))
    pitch_c = _clean_nan_1d(_fit(pitch_deg))
    roll_c = _clean_nan_1d(_fit(roll_deg))
    yaw_c = _clean_nan_1d(_fit(yaw_deg))

    mic_env = compute_rms_envelope(mic_c, mic_rate_hz, window_ms=45.0)
    semg1_env = compute_rms_envelope(semg1_c, mic_rate_hz, window_ms=55.0)
    semg2_env = compute_rms_envelope(semg2_c, mic_rate_hz, window_ms=55.0)
    imu_env = compute_imu_angular_speed(pitch_c, roll_c, yaw_c, mic_rate_hz, smooth_ms=80.0)

    return OrcAnalysisDataset(
        name=name,
        profile=profile,
        mic_rate_hz=int(mic_rate_hz),
        semg_rate_hz=int(semg_rate_hz),
        imu_rate_hz=int(imu_rate_hz),
        mic_bits=int(mic_bits),
        semg_bits=int(semg_bits),
        t_s=t_arr,
        mic=mic_c,
        semg_ch1=semg1_c,
        semg_ch2=semg2_c,
        pitch_deg=pitch_c,
        roll_deg=roll_c,
        yaw_deg=yaw_c,
        mic_rms_env=mic_env,
        semg1_rms_env=semg1_env,
        semg2_rms_env=semg2_env,
        imu_vel_env=imu_env,
        segments=list(segments) if segments else [],
    )


MIN_RATE_HZ = 1
MAX_RATE_HZ = 100_000
MIN_BITS = 1
MAX_BITS = 32


def _bounded_metadata(mat: dict, key: str, default: int, low: int, high: int) -> int:
    """Read one integer metadata field of a ``.mat`` file and check its range.

    Rates and bit depths come from a file that may be damaged or hand-edited.
    Envelope and playback cost grow with the rate, and a bit depth of tens of
    thousands overflows the audio conversion, so out-of-range values are refused
    before any signal processing starts.

    Args:
        mat: Variables returned by ``scipy.io.loadmat`` with ``squeeze_me=True``.
        key: Variable name, for example ``"mic_rate_hz"``.
        default: Value used when the variable is absent.
        low: Smallest accepted value, inclusive.
        high: Largest accepted value, inclusive.

    Returns:
        The value as an integer.

    Raises:
        ValueError: If the value is not a finite number inside ``[low, high]``.
    """
    try:
        value = float(np.asarray(mat.get(key, default), dtype=np.float64).reshape(-1)[0])
    except (TypeError, ValueError, IndexError):
        raise ValueError(f"O arquivo tem um valor inválido em '{key}'.") from None
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"O arquivo tem '{key}' fora da faixa aceita ({low} a {high}): {value:g}.")
    return int(value)


def load_mat_dataset(path: Path) -> OrcAnalysisDataset:
    """Load an ORC synchronized ``.mat`` file into an :class:`OrcAnalysisDataset`.

    Args:
        path: Path to a ``.mat`` file generated by :meth:`OrcCapture.save_mat`
            or exported by this analyzer.

    Returns:
        Populated dataset with envelopes and any stored or auto-detected segments.

    Raises:
        ValueError: If the ``.mat`` file does not contain recognizable ORC series, or
            a sample rate (1 to 100000 Hz) or bit depth (1 to 32) is outside its range.
    """
    from scipy.io import loadmat

    mat = loadmat(str(path), squeeze_me=True)
    profile = str(mat.get("profile", "ECO"))
    mic_rate = _bounded_metadata(mat, "mic_rate_hz", MIC_RATE_HZ, MIN_RATE_HZ, MAX_RATE_HZ)
    semg_rate = _bounded_metadata(mat, "semg_rate_hz", SEMG_RATE_HZ, MIN_RATE_HZ, MAX_RATE_HZ)
    imu_rate = _bounded_metadata(mat, "imu_rate_hz", IMU_RATE_HZ, MIN_RATE_HZ, MAX_RATE_HZ)
    mic_bits = _bounded_metadata(mat, "mic_bits", 8, MIN_BITS, MAX_BITS)
    semg_bits = _bounded_metadata(mat, "semg_bits", 12, MIN_BITS, MAX_BITS)

    mic_arr = None
    for key in ("mic_pcm16", "mic_pcm12", "mic_pcm8", "mic"):
        if key in mat:
            mic_arr = np.asarray(mat[key], dtype=np.float32).reshape(-1)
            break
    if mic_arr is None and "data_aligned" in mat:
        aligned = np.asarray(mat["data_aligned"], dtype=np.float32)
        if aligned.ndim == 2 and aligned.shape[1] >= 7:
            t_s = aligned[:, 0].astype(np.float64)
            mic_arr = aligned[:, 1]
            semg1 = aligned[:, 2]
            semg2 = aligned[:, 3]
            pitch = aligned[:, 4]
            roll = aligned[:, 5]
            yaw = aligned[:, 6]
            return build_analysis_dataset(
                name=Path(path).name,
                profile=profile,
                mic_rate_hz=mic_rate,
                semg_rate_hz=semg_rate,
                imu_rate_hz=imu_rate,
                mic_bits=mic_bits,
                semg_bits=semg_bits,
                t_s=t_s,
                mic=mic_arr,
                semg_ch1=semg1,
                semg_ch2=semg2,
                pitch_deg=pitch,
                roll_deg=roll,
                yaw_deg=yaw,
            )
    if mic_arr is None or len(mic_arr) == 0:
        raise ValueError(f"Arquivo {Path(path).name} não contém canais ORC válidos.")

    n = len(mic_arr)
    t_s = np.asarray(mat.get("t_s", np.arange(n, dtype=np.float64) / max(1, mic_rate)), dtype=np.float64).reshape(-1)
    semg1 = np.asarray(mat.get("semg_ch1", np.zeros(n, dtype=np.float32)), dtype=np.float32).reshape(-1)
    semg2 = np.asarray(mat.get("semg_ch2", np.zeros(n, dtype=np.float32)), dtype=np.float32).reshape(-1)
    pitch = np.asarray(mat.get("pitch_deg", np.zeros(n, dtype=np.float32)), dtype=np.float32).reshape(-1)
    roll = np.asarray(mat.get("roll_deg", np.zeros(n, dtype=np.float32)), dtype=np.float32).reshape(-1)
    yaw = np.asarray(mat.get("yaw_deg", np.zeros(n, dtype=np.float32)), dtype=np.float32).reshape(-1)

    segments: list[OrcLabeledSegment] = []
    if "ml_segment_bounds_s" in mat and "ml_segment_labels" in mat:
        bounds = np.atleast_2d(np.asarray(mat["ml_segment_bounds_s"], dtype=np.float64))
        raw_labels = np.atleast_1d(mat["ml_segment_labels"])
        for idx in range(min(len(bounds), len(raw_labels))):
            s_val, e_val = float(bounds[idx, 0]), float(bounds[idx, 1])
            lbl = str(raw_labels[idx]).strip()
            if math.isfinite(s_val) and math.isfinite(e_val) and e_val > s_val and lbl:
                segments.append(OrcLabeledSegment(s_val, e_val, lbl, source="mat"))

    dataset = build_analysis_dataset(
        name=Path(path).name,
        profile=profile,
        mic_rate_hz=mic_rate,
        semg_rate_hz=semg_rate,
        imu_rate_hz=imu_rate,
        mic_bits=mic_bits,
        semg_bits=semg_bits,
        t_s=t_s,
        mic=mic_arr,
        semg_ch1=semg1,
        semg_ch2=semg2,
        pitch_deg=pitch,
        roll_deg=roll,
        yaw_deg=yaw,
        segments=segments,
    )
    return dataset


def dataset_from_snapshot(
    snapshot: OrcSnapshot,
    *,
    mic_rate_hz: int = MIC_RATE_HZ,
    semg_rate_hz: int = SEMG_RATE_HZ,
    imu_rate_hz: int = IMU_RATE_HZ,
    mic_bits: int = 8,
    semg_bits: int = 12,
    profile: str = "SESSÃO AO VIVO",
) -> OrcAnalysisDataset:
    """Create an :class:`OrcAnalysisDataset` from the live 5-second workstation buffer.

    Args:
        snapshot: Current snapshot returned by :meth:`OrcCapture.snapshot`.
        mic_rate_hz: Active microphone sample rate in Hz.
        semg_rate_hz: Active sEMG sample rate in Hz.
        imu_rate_hz: Active IMU sample rate in Hz.
        mic_bits: Active microphone resolution in bits.
        semg_bits: Active sEMG resolution in bits.
        profile: Label describing the active transport mode.

    Returns:
        Normalized dataset with no segments; labeling is always manual.

    Raises:
        ValueError: If the live snapshot contains no received samples yet.
    """
    mic_arr = np.asarray(snapshot.mic, dtype=np.float32)
    semg1_arr = np.asarray(snapshot.semg[0], dtype=np.float32)
    semg2_arr = np.asarray(snapshot.semg[1], dtype=np.float32)
    if len(mic_arr) == 0 and len(semg1_arr) == 0:
        raise ValueError("O buffer da sessão atual está vazio. Inicie o Play ou abra um arquivo .mat.")
    if len(mic_arr) == 0:
        mic_arr = np.zeros(len(semg1_arr), dtype=np.float32)
    n = len(mic_arr)
    t_s = np.arange(n, dtype=np.float64) / float(max(1, mic_rate_hz))
    pitch = np.asarray(snapshot.imu[0], dtype=np.float32) if len(snapshot.imu[0]) else np.zeros(n, dtype=np.float32)
    roll = np.asarray(snapshot.imu[1], dtype=np.float32) if len(snapshot.imu[1]) else np.zeros(n, dtype=np.float32)
    yaw = np.asarray(snapshot.imu[2], dtype=np.float32) if len(snapshot.imu[2]) else np.zeros(n, dtype=np.float32)

    dataset = build_analysis_dataset(
        name="Sessão Capturada (Buffer Atual)",
        profile=profile,
        mic_rate_hz=mic_rate_hz,
        semg_rate_hz=semg_rate_hz,
        imu_rate_hz=imu_rate_hz,
        mic_bits=mic_bits,
        semg_bits=semg_bits,
        t_s=t_s,
        mic=mic_arr,
        semg_ch1=semg1_arr,
        semg_ch2=semg2_arr,
        pitch_deg=pitch,
        roll_deg=roll,
        yaw_deg=yaw,
    )
    return dataset


def _fast_psd(centered: np.ndarray, rate_hz: int) -> tuple[np.ndarray, np.ndarray]:
    """Compute a fast Hann-windowed power spectrum using pure NumPy rfft."""
    n = len(centered)
    win = np.hanning(n)
    spec = np.fft.rfft(centered * win)
    psd = (spec.real * spec.real + spec.imag * spec.imag) / max(1.0, float(n * rate_hz))
    freqs = np.fft.rfftfreq(n, d=1.0 / float(max(1, rate_hz)))
    return freqs, psd


def _emg_spectral_features(samples: np.ndarray, rate_hz: int) -> tuple[float, float]:
    """Compute Median Frequency (MDF) and Mean Frequency (MNF) in Hz via pure NumPy PSD."""
    if len(samples) < 16:
        return 0.0, 0.0
    centered = samples.astype(np.float64) - float(np.mean(samples))
    freqs, psd = _fast_psd(centered, rate_hz)
    valid = (freqs >= 15.0) & (freqs <= min(rate_hz * 0.48, 750.0))
    if not np.any(valid):
        return 0.0, 0.0
    f_band = freqs[valid]
    p_band = np.maximum(0.0, psd[valid])
    total_power = float(np.sum(p_band))
    if total_power <= 1e-12:
        return 0.0, 0.0
    mnf = float(np.sum(f_band * p_band) / total_power)
    cum = np.cumsum(p_band)
    mdf_idx = int(np.searchsorted(cum, 0.5 * total_power))
    mdf = float(f_band[min(mdf_idx, len(f_band) - 1)])
    return mdf, mnf


def _emg_time_features(samples: np.ndarray, rate_hz: int) -> tuple[float, float, float, float, float, float]:
    """Compute RMS, MAV, WL/s, ZC/s, SSC/s, and Peak for one sEMG channel."""
    if len(samples) == 0:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    x = samples.astype(np.float64) - float(np.mean(samples))
    dur_s = max(1e-3, len(x) / float(max(1, rate_hz)))
    rms = float(np.sqrt(np.mean(x * x)))
    mav = float(np.mean(np.abs(x)))
    peak = float(np.max(np.abs(x)))
    if len(x) < 3:
        return rms, mav, 0.0, 0.0, 0.0, peak
    diffs = np.abs(np.diff(x))
    wl = float(np.sum(diffs) / dur_s)
    deadzone = max(2.0, 0.12 * rms)
    x0, x1 = x[:-1], x[1:]
    zc_mask = ((x0 * x1) < 0.0) & (np.abs(x1 - x0) >= deadzone)
    zc_hz = float(np.sum(zc_mask) / dur_s)
    d1 = x[1:-1] - x[:-2]
    d2 = x[1:-1] - x[2:]
    ssc_mask = ((d1 * d2) > 0.0) & ((np.abs(d1) >= deadzone) | (np.abs(d2) >= deadzone))
    ssc_hz = float(np.sum(ssc_mask) / dur_s)
    return rms, mav, wl, zc_hz, ssc_hz, peak


def _mic_features(samples: np.ndarray, rate_hz: int) -> tuple[float, float, float, float, float, float]:
    """Compute RMS, Peak, ZCR (Hz), Spectral Centroid (Hz), Bandwidth (Hz), and 150-800 Hz Ratio."""
    if len(samples) == 0:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    x = samples.astype(np.float64) - float(np.mean(samples))
    dur_s = max(1e-3, len(x) / float(max(1, rate_hz)))
    rms = float(np.sqrt(np.mean(x * x)))
    peak = float(np.max(np.abs(x)))
    deadzone = max(0.5, 0.1 * rms)
    zc_hz = float(np.sum(((x[:-1] * x[1:]) < 0.0) & (np.abs(x[1:] - x[:-1]) >= deadzone)) / dur_s) if len(x) > 1 else 0.0
    if len(x) < 16:
        return rms, peak, zc_hz, 0.0, 0.0, 0.0
    freqs, psd = _fast_psd(x, rate_hz)
    p = np.maximum(0.0, psd)
    total_p = float(np.sum(p))
    if total_p <= 1e-12:
        return rms, peak, zc_hz, 0.0, 0.0, 0.0
    centroid = float(np.sum(freqs * p) / total_p)
    bandwidth = float(np.sqrt(np.sum(((freqs - centroid) ** 2) * p) / total_p))
    swallow_band = (freqs >= 150.0) & (freqs <= 800.0)
    ratio = float(np.sum(p[swallow_band]) / total_p) if np.any(swallow_band) else 0.0
    return rms, peak, zc_hz, centroid, bandwidth, ratio


def extract_dataset_features(
    dataset: OrcAnalysisDataset,
    segments: list[OrcLabeledSegment] | None = None,
) -> list[OrcFeatureRow]:
    """Extract the 25 standardized biomedical features for all annotated segments.

    Args:
        dataset: Synchronized dataset containing sensor arrays.
        segments: Optional explicit segment list (defaults to ``dataset.segments``).

    Returns:
        List of :class:`OrcFeatureRow` ready for table display, ML training, or export.
    """
    target_segments = dataset.segments if segments is None else segments
    rows: list[OrcFeatureRow] = []
    if len(dataset.t_s) == 0:
        return rows
    t0 = float(dataset.t_s[0])
    rate = dataset.mic_rate_hz
    n = len(dataset.t_s)

    for idx, seg in enumerate(target_segments, start=1):
        i0 = max(0, min(n - 1, int(round((seg.start_s - t0) * rate))))
        i1 = max(i0 + 1, min(n, int(round((seg.end_s - t0) * rate)) + 1))

        s1 = dataset.semg_ch1[i0:i1]
        s2 = dataset.semg_ch2[i0:i1]
        mc = dataset.mic[i0:i1]
        pt = dataset.pitch_deg[i0:i1]
        rl = dataset.roll_deg[i0:i1]
        yw = dataset.yaw_deg[i0:i1]
        iv = dataset.imu_vel_env[i0:i1]

        s1_rms, s1_mav, s1_wl, s1_zc, s1_ssc, s1_pk = _emg_time_features(s1, rate)
        s1_mdf, s1_mnf = _emg_spectral_features(s1, rate)

        s2_rms, s2_mav, s2_wl, _s2_zc, _s2_ssc, _s2_pk = _emg_time_features(s2, rate)
        s2_mdf, _s2_mnf = _emg_spectral_features(s2, rate)

        m_rms, m_pk, m_zcr, m_cent, m_bw, m_ratio = _mic_features(mc, rate)

        p_mean = float(np.mean(pt)) if len(pt) else 0.0
        r_mean = float(np.mean(rl)) if len(rl) else 0.0
        y_mean = float(np.mean(yw)) if len(yw) else 0.0
        p_ptp = float(np.ptp(pt)) if len(pt) else 0.0
        r_ptp = float(np.ptp(rl)) if len(rl) else 0.0
        y_ptp = float(np.ptp(yw)) if len(yw) else 0.0
        v_rms = float(np.sqrt(np.mean(iv * iv))) if len(iv) else 0.0

        values = (
            s1_rms, s1_mav, s1_wl, s1_zc, s1_ssc, s1_pk, s1_mdf, s1_mnf,
            s2_rms, s2_mav, s2_wl, s2_mdf,
            m_rms, m_pk, m_zcr, m_cent, m_bw, m_ratio,
            p_mean, r_mean, y_mean, p_ptp, r_ptp, y_ptp, v_rms,
        )
        rows.append(
            OrcFeatureRow(
                index=idx,
                label=seg.label,
                start_s=seg.start_s,
                end_s=seg.end_s,
                duration_ms=round((seg.end_s - seg.start_s) * 1000.0, 1),
                source=seg.source,
                values=values,
            )
        )
    return rows


def _predict_single(
    z_vec: np.ndarray,
    x_train_z: np.ndarray,
    y_train: np.ndarray,
    n_classes: int,
    classifier: str,
) -> int:
    """Predict class index for one Z-scored vector using pure NumPy."""
    if classifier == "knn":
        dists = np.linalg.norm(x_train_z - z_vec, axis=1)
        k = min(3, len(dists))
        nearest = np.argsort(dists)[:k]
        weights = np.zeros(n_classes, dtype=np.float64)
        for idx in nearest:
            w = 1.0 / (float(dists[idx]) + 1e-4)
            weights[int(y_train[idx])] += w
        return int(np.argmax(weights))

    if classifier == "gnb":
        best_c = 0
        best_ll = -1e30
        for c in range(n_classes):
            sub = x_train_z[y_train == c]
            if len(sub) == 0:
                continue
            mu = np.mean(sub, axis=0)
            var = np.var(sub, axis=0) + 0.15
            ll = -0.5 * float(np.sum(np.log(var) + ((z_vec - mu) ** 2) / var))
            if ll > best_ll:
                best_ll = ll
                best_c = c
        return best_c

    # Default: "centroid" (Nearest Class Centroid in standardized space — ideal for embedded C)
    best_c = 0
    best_d = 1e30
    for c in range(n_classes):
        sub = x_train_z[y_train == c]
        if len(sub) == 0:
            continue
        centroid = np.mean(sub, axis=0)
        d = float(np.sum((z_vec - centroid) ** 2))
        if d < best_d:
            best_d = d
            best_c = c
    return best_c


def train_and_evaluate_ml(
    rows: list[OrcFeatureRow],
    *,
    classifier: str = "centroid",
) -> OrcMLReport:
    """Project features to 2D PCA and cross-validate a classifier with leave-one-out.

    Args:
        rows: Extracted feature rows. Every class needs at least
            :data:`MIN_SAMPLES_PER_CLASS` rows and at least two classes must exist.
        classifier: One of ``"centroid"`` (Centróide Mais Próximo / C-exportable),
            ``"knn"`` (k-NN ponderado, k=3), or ``"gnb"`` (Naive Bayes Gaussiano).

    Returns:
        :class:`OrcMLReport` with confusion matrix, PCA scatter points and explained variance.

    Raises:
        ValueError: If there are fewer than two classes or a class has too few samples.
    """
    check_ml_readiness(rows)

    x_raw = np.asarray([r.values for r in rows], dtype=np.float64)
    labels = tuple(r.label for r in rows)
    class_names = tuple(dict.fromkeys(labels))
    class_to_idx = {name: idx for idx, name in enumerate(class_names)}
    y = np.asarray([class_to_idx[lbl] for lbl in labels], dtype=np.int32)
    n_samples, n_features = x_raw.shape
    n_classes = len(class_names)

    # Z-score standardization
    means = np.mean(x_raw, axis=0)
    stds = np.std(x_raw, axis=0)
    safe_stds = np.where(stds > 1e-8, stds, 1.0)
    x_z = (x_raw - means) / safe_stds

    # 2D PCA via SVD
    u, s_vals, _vt = np.linalg.svd(x_z, full_matrices=False)
    coords_full = u * s_vals
    pca_2d = np.zeros((n_samples, 2), dtype=np.float32)
    if coords_full.shape[1] >= 1:
        pca_2d[:, 0] = coords_full[:, 0].astype(np.float32)
    if coords_full.shape[1] >= 2:
        pca_2d[:, 1] = coords_full[:, 1].astype(np.float32)
    total_var = float(np.sum(s_vals ** 2))
    v1 = float((s_vals[0] ** 2) / total_var) if total_var > 0 and len(s_vals) >= 1 else 0.0
    v2 = float((s_vals[1] ** 2) / total_var) if total_var > 0 and len(s_vals) >= 2 else 0.0

    # Class centroids in Z-score space (embedded C export and PCA overlay)
    centroids = np.zeros((n_classes, n_features), dtype=np.float64)
    for c in range(n_classes):
        sub = x_z[y == c]
        if len(sub):
            centroids[c] = np.mean(sub, axis=0)

    # Leave-one-out: standardization is refit without the held-out sample so it cannot leak.
    confusion = np.zeros((n_classes, n_classes), dtype=np.int32)
    preds: list[str] = []
    for i in range(n_samples):
        mask = np.ones(n_samples, dtype=bool)
        mask[i] = False
        x_tr_raw = x_raw[mask]
        y_tr = y[mask]
        mu_tr = np.mean(x_tr_raw, axis=0)
        sd_tr = np.std(x_tr_raw, axis=0)
        sd_tr = np.where(sd_tr > 1e-8, sd_tr, 1.0)
        x_tr_z = (x_tr_raw - mu_tr) / sd_tr
        z_test = (x_raw[i] - mu_tr) / sd_tr
        pred_c = _predict_single(z_test, x_tr_z, y_tr, n_classes, classifier)
        confusion[int(y[i]), pred_c] += 1
        preds.append(class_names[pred_c])

    correct = int(np.trace(confusion))
    acc = round(100.0 * correct / float(max(1, n_samples)), 1)
    clf_titles = {
        "centroid": "Centróide Mais Próximo (Exportável p/ C nRF5340)",
        "knn": "k-Vizinhos Mais Próximos (k-NN Ponderado, k=3)",
        "gnb": "Naive Bayes Gaussiano",
    }
    return OrcMLReport(
        classifier_name=clf_titles.get(classifier, classifier),
        accuracy_percent=acc,
        class_names=class_names,
        confusion_matrix=confusion,
        pca_coords=pca_2d,
        pca_variance_ratio=(round(v1 * 100.0, 1), round(v2 * 100.0, 1)),
        sample_labels=labels,
        predicted_labels=tuple(preds),
        feature_means=means,
        feature_stds=safe_stds,
        class_centroids=centroids,
    )


def check_ml_readiness(rows: list[OrcFeatureRow]) -> None:
    """Validate that the labeled rows can support a meaningful leave-one-out evaluation.

    Args:
        rows: Extracted feature rows.

    Raises:
        ValueError: With a Portuguese message naming the classes that need more samples.
    """
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.label] = counts.get(row.label, 0) + 1
    if len(counts) < 2:
        raise ValueError("Rotule pelo menos 2 classes diferentes para treinar o classificador.")
    short = [f"{name} ({n}/{MIN_SAMPLES_PER_CLASS})" for name, n in counts.items() if n < MIN_SAMPLES_PER_CLASS]
    if short:
        raise ValueError(f"Faltam amostras (mínimo {MIN_SAMPLES_PER_CLASS} por classe): " + ", ".join(short) + ".")


def export_ml_csv(path: Path, rows: list[OrcFeatureRow]) -> None:
    """Export all labeled windows and their 25 features to a UTF-8 CSV table.

    Args:
        path: Destination ``.csv`` file path.
        rows: Feature rows to write.
    """
    header = ["index", "label", "start_s", "end_s", "duration_ms", "source"] + [spec.key for spec in FEATURE_SPECS]
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for row in rows:
            writer.writerow([
                row.index,
                row.label,
                f"{row.start_s:.3f}",
                f"{row.end_s:.3f}",
                f"{row.duration_ms:.1f}",
                row.source,
                *(f"{val:.6g}" for val in row.values),
            ])


def export_ml_mat(
    path: Path,
    dataset: OrcAnalysisDataset,
    rows: list[OrcFeatureRow],
    report: OrcMLReport | None = None,
) -> None:
    """Export synchronized time series, segment labels, and ML feature matrix to MATLAB ``.mat``.

    Args:
        path: Destination ``.mat`` file path.
        dataset: Active dataset.
        rows: Extracted feature table.
        report: Optional trained ML report to include PCA coordinates and centroids.
    """
    x_mat = np.asarray([r.values for r in rows], dtype=np.float32) if rows else np.zeros((0, len(FEATURE_SPECS)), dtype=np.float32)
    bounds = np.asarray([[r.start_s, r.end_s] for r in rows], dtype=np.float64) if rows else np.zeros((0, 2), dtype=np.float64)
    labels = np.asarray([r.label for r in rows], dtype=object)
    feature_names = np.asarray([spec.key for spec in FEATURE_SPECS], dtype=object)

    payload: dict[str, object] = {
        "profile": dataset.profile,
        "mic_rate_hz": dataset.mic_rate_hz,
        "semg_rate_hz": dataset.semg_rate_hz,
        "imu_rate_hz": dataset.imu_rate_hz,
        "mic_bits": dataset.mic_bits,
        "semg_bits": dataset.semg_bits,
        "t_s": dataset.t_s.reshape(-1, 1),
        "mic": dataset.mic.reshape(-1, 1),
        "semg_ch1": dataset.semg_ch1.reshape(-1, 1),
        "semg_ch2": dataset.semg_ch2.reshape(-1, 1),
        "pitch_deg": dataset.pitch_deg.reshape(-1, 1),
        "roll_deg": dataset.roll_deg.reshape(-1, 1),
        "yaw_deg": dataset.yaw_deg.reshape(-1, 1),
        "ml_feature_names": feature_names,
        "ml_X_features": x_mat,
        "ml_segment_bounds_s": bounds,
        "ml_segment_labels": labels,
    }
    if report is not None:
        payload["ml_class_names"] = np.asarray(report.class_names, dtype=object)
        payload["ml_confusion_matrix"] = report.confusion_matrix
        payload["ml_pca_2d"] = report.pca_coords
        payload["ml_feature_means"] = report.feature_means.astype(np.float32)
        payload["ml_feature_stds"] = report.feature_stds.astype(np.float32)
        payload["ml_class_centroids"] = report.class_centroids.astype(np.float32)
        payload["ml_cv_accuracy_percent"] = float(report.accuracy_percent)

    from scipy.io import savemat

    with open(path, "wb") as output:
        savemat(output, payload, do_compression=True)


def _c_float(value) -> str:
    """Format one number as a C ``float`` literal that reads back as the same float32.

    ``str`` of a NumPy ``float32`` is the shortest text that round-trips, so a
    spread of 1.16e-7 stays ``1.16e-07f`` instead of becoming ``0.000000f``,
    which the firmware would then divide by.

    Raises:
        ValueError: If the value is not finite, or overflows ``float32``.
    """
    number = np.float32(float(value))
    if not math.isfinite(float(number)) or not math.isfinite(float(value)):
        raise ValueError("O modelo tem valores não finitos e não pode ser exportado para C.")
    text = str(number)
    if "." not in text and "e" not in text:
        text += ".0"
    return text + "f"


def _c_string_body(text: str) -> str:
    """Escape ``text`` for use between the quotes of a C string literal.

    Control characters use three-digit octal escapes because a hexadecimal escape
    would absorb a following hex digit. ``?`` is escaped to avoid trigraphs.
    """
    escaped = []
    for char in str(text):
        if char in '\\"?':
            escaped.append("\\" + char)
        elif char == "\n":
            escaped.append("\\n")
        elif ord(char) < 32 or ord(char) == 127:
            escaped.append(f"\\{ord(char):03o}")
        else:
            escaped.append(char)
    return "".join(escaped)


def _c_comment(text: str) -> str:
    """Return ``text`` on one line that cannot open or close a C comment."""
    flat = " ".join(str(text).split())
    return flat.replace("*/", "* /").replace("/*", "/ *")


def export_ml_c_header(path: Path, report: OrcMLReport) -> None:
    """Generate a standalone ANSI C header (``.h``) for embedded classification on the nRF5340.

    Exports the Z-score normalization vectors, class centroids, and a zero-allocation
    ``orc_ml_predict_class()`` function suitable for Cortex-M33F firmware.

    Class names are escaped and numbers keep full float32 precision. Nothing is
    written if a value is not finite.

    Args:
        path: Destination ``.h`` file path.
        report: Trained :class:`OrcMLReport`.

    Raises:
        ValueError: If the model contains NaN or infinite values.
    """
    n_feat = len(FEATURE_SPECS)
    n_cls = len(report.class_names)

    def _fmt_arr(vals) -> str:
        return ", ".join(_c_float(v) for v in vals)

    lines = [
        "/*",
        " * Auto-generated by ORC Workstation — Embedded Machine Learning Model",
        f" * Classifier: {_c_comment(report.classifier_name)}",
        f" * Leave-one-out accuracy of the chosen classifier: {report.accuracy_percent:.1f}%",
        " * Embedded inference below always uses the nearest class centroid in Z-score space.",
        " * Target: Nordic nRF5340 Application Core (Arm Cortex-M33F)",
        " */",
        "#ifndef ORC_ML_MODEL_H_",
        "#define ORC_ML_MODEL_H_",
        "",
        "#include <stdint.h>",
        "",
        f"#define ORC_ML_NUM_FEATURES {n_feat}U",
        f"#define ORC_ML_NUM_CLASSES  {n_cls}U",
        "",
        "/* Ordem das 25 features no vetor de entrada: */",
    ]
    for idx, spec in enumerate(FEATURE_SPECS):
        lines.append(f"/* [{idx:2d}] {spec.key:<20s} ({spec.unit}) - {spec.label} */")

    lines.append("")
    lines.append("static const char* const orc_ml_class_names[ORC_ML_NUM_CLASSES] = {")
    for name in report.class_names:
        lines.append(f'    "{_c_string_body(name)}",')
    lines.append("};")
    lines.append("")
    lines.append(f"static const float orc_ml_feature_mean[ORC_ML_NUM_FEATURES] = {{ {_fmt_arr(report.feature_means)} }};")
    lines.append(f"static const float orc_ml_feature_std[ORC_ML_NUM_FEATURES]  = {{ {_fmt_arr(report.feature_stds)} }};")
    lines.append("")
    lines.append("static const float orc_ml_class_centroids[ORC_ML_NUM_CLASSES][ORC_ML_NUM_FEATURES] = {")
    for c_idx, name in enumerate(report.class_names):
        lines.append(f"    /* Classe {c_idx}: {_c_comment(name)} */")
        lines.append(f"    {{ {_fmt_arr(report.class_centroids[c_idx])} }},")
    lines.append("};")
    lines.append("")
    lines.extend([
        "static inline uint8_t orc_ml_predict_class(const float features[ORC_ML_NUM_FEATURES])",
        "{",
        "    float z[ORC_ML_NUM_FEATURES];",
        "    for (uint32_t j = 0U; j < ORC_ML_NUM_FEATURES; ++j) {",
        "        z[j] = (features[j] - orc_ml_feature_mean[j]) / orc_ml_feature_std[j];",
        "    }",
        "    uint8_t best_class = 0U;",
        "    float best_dist_sq = 1.0e30f;",
        "    for (uint8_t c = 0U; c < ORC_ML_NUM_CLASSES; ++c) {",
        "        float dist_sq = 0.0f;",
        "        for (uint32_t j = 0U; j < ORC_ML_NUM_FEATURES; ++j) {",
        "            float d = z[j] - orc_ml_class_centroids[c][j];",
        "            dist_sq += d * d;",
        "        }",
        "        if (dist_sq < best_dist_sq) {",
        "            best_dist_sq = dist_sq;",
        "            best_class = c;",
        "        }",
        "    }",
        "    return best_class;",
        "}",
        "",
        "#endif /* ORC_ML_MODEL_H_ */",
        "",
    ])
    Path(path).write_text("\n".join(lines), encoding="utf-8")


LABELS_SUFFIX = ".labels.json"


def labels_path_for(recording: Path) -> Path:
    """Return the sidecar path that stores labels and classes next to ``recording``."""
    recording = Path(recording)
    return recording.with_name(recording.stem + LABELS_SUFFIX)


def save_segment_labels(path: Path, segments: list[OrcLabeledSegment], classes: dict[str, str]) -> None:
    """Persist labeled segments and the editable class palette atomically as UTF-8 JSON.

    Args:
        path: Destination ``*.labels.json`` file.
        segments: Labeled intervals in seconds on the recording timeline.
        classes: Mapping of class name to ``#rrggbb`` color.

    Raises:
        OSError: If the file cannot be written; any previous file is left untouched.
    """
    payload = {
        "version": 1,
        "classes": classes,
        "segments": [{"start_s": s.start_s, "end_s": s.end_s, "label": s.label} for s in segments],
    }
    temporary = Path(str(path) + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    # Replace only after a complete write so a crash never truncates earlier labeling work.
    os.replace(temporary, path)


def read_segment_labels(path: Path) -> tuple[list[OrcLabeledSegment], dict[str, str]] | None:
    """Read a sidecar written by :func:`save_segment_labels`, refusing anything doubtful.

    Unlike :func:`load_segment_labels` this never turns a damaged file into an
    empty one: the caller would then save over it and lose the labeling work.

    Args:
        path: Source ``*.labels.json`` file.

    Returns:
        ``None`` if the file does not exist. Otherwise ``(segments, classes)``,
        where an empty ``segments`` list means the user really has no labels.

    Raises:
        ValueError: If the file cannot be read or is not a valid sidecar (bad
            JSON, wrong structure, non-numeric or non-finite times, ``end <= start``
            or a blank label). The message says what is wrong.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise ValueError(f"não foi possível ler o arquivo ({error})") from error
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as error:
        raise ValueError(f"o conteúdo não é um JSON válido ({error})") from error
    if not isinstance(data, dict):
        raise ValueError("a raiz do arquivo deve ser um objeto JSON")
    raw_classes = data.get("classes", {})
    if not isinstance(raw_classes, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in raw_classes.items()):
        raise ValueError("'classes' deve mapear nomes de classe para cores em texto")
    raw_segments = data.get("segments", [])
    if not isinstance(raw_segments, list):
        raise ValueError("'segments' deve ser uma lista")
    segments: list[OrcLabeledSegment] = []
    for position, item in enumerate(raw_segments, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"o rótulo {position} não é um objeto")
        try:
            start, end = float(item["start_s"]), float(item["end_s"])
            label = str(item["label"]).strip()
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"o rótulo {position} tem campos ausentes ou inválidos") from None
        if not (math.isfinite(start) and math.isfinite(end)) or end <= start or not label:
            raise ValueError(f"o rótulo {position} tem tempos inválidos ou nome vazio")
        segments.append(OrcLabeledSegment(start, end, label, source="manual"))
    segments.sort(key=lambda seg: (seg.start_s, seg.end_s))
    return segments, dict(raw_classes)


def quarantine_segment_labels(path: Path) -> Path:
    """Move an invalid sidecar aside so a later autosave cannot overwrite it.

    Args:
        path: The ``*.labels.json`` file that :func:`read_segment_labels` rejected.

    Returns:
        New path, the old name followed by ``.invalid-<date>-<time>``; a counter is
        added if that name is taken.

    Raises:
        OSError: If the file cannot be renamed.
    """
    path = Path(path)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    attempt = 0
    while True:
        suffix = f".invalid-{stamp}" + (f"-{attempt}" if attempt else "")
        target = path.with_name(path.name + suffix)
        if not target.exists():
            # rename (not replace) refuses an existing name on Windows, which keeps
            # an earlier quarantined copy safe even if two loads race.
            try:
                os.rename(path, target)
                return target
            except FileExistsError:
                pass
        attempt += 1


def load_segment_labels(path: Path) -> tuple[list[OrcLabeledSegment], dict[str, str]]:
    """Read a sidecar leniently: a missing or invalid file yields empty results.

    Kept for callers that only want a best-effort read. Code that later saves
    labels must use :func:`read_segment_labels` so damage is reported.

    Args:
        path: Source ``*.labels.json`` file.

    Returns:
        Tuple ``(segments, classes)``; both empty if the file is missing or invalid.
    """
    try:
        result = read_segment_labels(path)
    except ValueError:
        return [], {}
    return result if result is not None else ([], {})

