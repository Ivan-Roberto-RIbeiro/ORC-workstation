"""Verify the IMU reference (zero) and angle wrap-around handling without hardware."""

import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from test_orc import frame
from tiresias_workstation.adapters.orc_protocol import decode_orc_packet
from tiresias_workstation.application.orc_capture import OrcCapture
from tiresias_workstation.application.orc_ml_analyzer import compute_imu_angular_speed
from tiresias_workstation.domain.orientation import relative_angles


def rz(degrees):
    """Rotate about the vertical world axis."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return np.array(((c, -s, 0), (s, c, 0), (0, 0, 1)))


def ry(degrees):
    """Rotate about the lateral axis."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return np.array(((c, 0, s), (0, 1, 0), (-s, 0, c)))


def rx(degrees):
    """Rotate about the forward axis."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return np.array(((1, 0, 0), (0, c, -s), (0, s, c)))


def wire_angles(rotation):
    """Return the integer pitch, roll and yaw the firmware would send for a rotation."""
    horizontal = math.hypot(rotation[2, 1], rotation[2, 2])
    pitch = math.atan2(-rotation[2, 0], horizontal)
    if horizontal < 1e-3:
        roll, yaw = 0.0, math.atan2(-rotation[0, 1], rotation[1, 1])
    else:
        roll = math.atan2(rotation[2, 1], rotation[2, 2])
        yaw = math.atan2(rotation[1, 0], rotation[0, 0])
    return tuple(round(math.degrees(value)) for value in (pitch, roll, yaw))


class OrientationReferenceTests(unittest.TestCase):
    """Express DK orientations relative to a captured pose."""

    def assert_angles(self, actual, expected, tolerance=2.0):
        """Compare three angles in degrees within the integer wire resolution."""
        for name, got, want in zip(("pitch", "roll", "yaw"), actual, expected):
            self.assertAlmostEqual(got, want, delta=tolerance, msg=f"{name}: {actual} != {expected}")

    def test_reference_pose_reads_zero_on_all_axes(self):
        """The captured pose is 0/0/0, including at the vertical singularity and near 180."""
        for pose in ((0, 0, 0), (-88, 170, -35), (2, 179, 91), (90, 0, 45), (-90, 0, -180)):
            with self.subTest(pose=pose):
                self.assert_angles(relative_angles(pose, pose), (0, 0, 0), tolerance=1e-6)

    def test_standing_board_reports_one_axis_per_movement(self):
        """With the PCB upright, turning, nodding and tilting each move a single angle."""
        poses = {
            "x vertical": rz(40) @ ry(90),
            "y vertical": rz(40) @ rx(90),
            "almost upright": rz(-120) @ ry(86) @ rx(4),
        }
        for name, start in poses.items():
            forward = math.degrees(math.atan2(start[1, 2], start[0, 2]))
            heading = rz(forward)
            moves = {
                (0, 0, 20): rz(20) @ start,
                (15, 0, 0): heading @ ry(15) @ heading.T @ start,
                (0, -25, 0): heading @ rx(-25) @ heading.T @ start,
            }
            for expected, moved in moves.items():
                with self.subTest(pose=name, expected=expected):
                    self.assert_angles(relative_angles(wire_angles(moved), wire_angles(start)), expected)

    def test_flat_board_keeps_the_firmware_axis_convention(self):
        """A board lying flat takes the heading from its X axis, as the DK button does."""
        start = rz(70)
        moved = rz(70) @ ry(10) @ rz(-70) @ start
        self.assert_angles(relative_angles(wire_angles(moved), wire_angles(start)), (10, 0, 0))


class CaptureReferenceTests(unittest.TestCase):
    """Apply the reference at ingestion so plots, labels and files agree."""

    def setUp(self):
        """Create an isolated capture."""
        self.capture = OrcCapture()
        self.addCleanup(self.capture.close)

    def ingest(self, sequence, pose, *, session=1):
        """Feed one valid three-axis packet."""
        pitch, roll, yaw = pose
        self.capture.ingest(decode_orc_packet(frame(sequence, session=session, imu=True,
                                                    pitch=pitch, roll=roll, yaw=yaw)))

    def angles(self):
        """Return the latest displayed angles."""
        packet = self.capture.snapshot().packet
        return packet.pitch, packet.roll, packet.yaw

    def test_zero_sets_all_three_angles_and_restarts_the_traces(self):
        """Zeroing affects the current reading at once and every following packet."""
        self.ingest(0, (10, -20, 30))
        self.capture.zero_imu()
        snapshot = self.capture.snapshot()
        self.assertEqual(self.angles(), (0, 0, 0))
        self.assertEqual(snapshot.imu, ((), (), ()))
        self.assertEqual(snapshot.imu_reference, (10, -20, 30))
        self.ingest(1, (10, -20, 30))
        self.assertEqual(self.capture.snapshot().imu, ((0,), (0,), (0,)))

    def test_second_zero_uses_the_sensor_pose_not_the_zeroed_one(self):
        """Repeating the reference replaces it instead of stacking corrections."""
        self.ingest(0, (10, 0, 0))
        self.capture.zero_imu()
        self.ingest(1, (30, 0, 0))
        self.assertEqual(self.angles(), (20, 0, 0))
        self.capture.zero_imu()
        self.assertEqual(self.capture.snapshot().imu_reference, (30, 0, 0))
        self.ingest(2, (30, 0, 0))
        self.assertEqual(self.angles(), (0, 0, 0))

    def test_zero_requires_a_current_reading_and_no_active_take(self):
        """Missing, invalid or stale data and a running take are refused."""
        with self.assertRaises(ValueError):
            self.capture.zero_imu()
        self.capture.ingest(decode_orc_packet(frame(0, yaw_packet=True)))
        with self.assertRaises(ValueError):
            self.capture.zero_imu()
        self.ingest(1, (10, 0, 0))
        last = self.capture.snapshot().last_received
        with patch("tiresias_workstation.application.orc_capture.time.monotonic", return_value=last + 2):
            with self.assertRaises(ValueError):
                self.capture.zero_imu()
        self.capture.begin_recording()
        with self.assertRaises(ValueError):
            self.capture.zero_imu()
        self.assertIsNone(self.capture.snapshot().imu_reference)

    def test_reference_survives_new_sessions_until_cleared(self):
        """Stop/Play keeps the reference; an explicit clear returns to DK angles."""
        self.ingest(0, (10, -20, 30))
        self.capture.zero_imu()
        self.capture.reset_stream()
        self.ingest(0, (10, -20, 30), session=2)
        self.assertEqual(self.angles(), (0, 0, 0))
        self.capture.clear_imu_reference()
        self.ingest(1, (10, -20, 30), session=2)
        self.assertEqual(self.angles(), (10, -20, 30))
        self.assertIsNone(self.capture.snapshot().imu_reference)

    def test_two_axis_packets_stay_without_yaw(self):
        """Referencing legacy packets never invents a yaw reading."""
        self.capture.ingest(decode_orc_packet(frame(0, imu=True, pitch=10, roll=5)))
        self.capture.zero_imu()
        self.capture.ingest(decode_orc_packet(frame(1, imu=True, pitch=10, roll=5)))
        self.assertEqual(self.angles(), (0, 0, None))

    def test_mat_file_stores_referenced_angles_and_the_reference(self):
        """A take records what the screen shows plus the pose needed to interpret it."""
        import scipy.io

        self.ingest(0, (10, -20, 30))
        self.capture.zero_imu()
        self.capture.begin_recording()
        self.ingest(1, (10, -20, 30))
        self.capture.stop_recording()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture.mat"
            self.capture.save_recording(path)
            mat = scipy.io.loadmat(str(path))
        self.assertEqual(float(mat["pitch_deg"][0, 0]), 0.0)
        self.assertEqual(float(mat["yaw_deg"][0, 0]), 0.0)
        self.assertEqual(mat["imu_reference_deg"].tolist(), [[10, -20, 30]])


class WrapAroundTests(unittest.TestCase):
    """Treat -180 and +180 degrees as the same direction."""

    def setUp(self):
        """Create an isolated capture with one lost packet across the wrap."""
        self.capture = OrcCapture()
        self.addCleanup(self.capture.close)

    def cross_the_wrap(self):
        """Feed yaw +170, lose one packet, then yaw -170."""
        self.capture.ingest(decode_orc_packet(frame(0, imu=True, yaw=170)))
        self.capture.ingest(decode_orc_packet(frame(2, imu=True, yaw=-170)))

    def test_live_history_interpolates_along_the_short_arc(self):
        """The filled point lies at 180 degrees instead of sweeping through zero."""
        self.cross_the_wrap()
        self.assertEqual(abs(self.capture.snapshot().imu[2][1]), 180)

    def test_mat_export_interpolates_along_the_short_arc(self):
        """Both the aligned and the per-block series cross at 180 degrees."""
        import scipy.io

        self.capture.begin_recording()
        self.cross_the_wrap()
        self.capture.stop_recording()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture.mat"
            self.capture.save_recording(path)
            mat = scipy.io.loadmat(str(path))
        self.assertAlmostEqual(abs(float(mat["yaw_deg"][40, 0])), 180.0, places=3)
        self.assertAlmostEqual(abs(float(mat["imu_block_deg"][1, 2])), 180.0, places=3)

    def test_angular_speed_ignores_the_wrap(self):
        """A two-degree move across the boundary is not a 358-degree rotation."""
        yaw = np.array([179.0] * 50 + [-179.0] * 50, dtype=np.float32)
        still = np.zeros(100, dtype=np.float32)
        speed = compute_imu_angular_speed(still, still, yaw, 50)
        self.assertLess(float(speed.max()), 120.0)


if __name__ == "__main__":
    unittest.main()
