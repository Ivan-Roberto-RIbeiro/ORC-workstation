"""The NumPy ``.mat`` builder must reproduce the previous per-sample builder exactly.

Takes are synthetic byte streams in the stored record formats, so no device is
needed. Every variable is compared for dtype, shape and value (NaN equal to NaN).
"""

import random
import struct
import unittest

import numpy as np

from tiresias_workstation.application.orc_capture import RECORD6_HEAD, RECORD_STRUCT, build_mat_payload
from tiresias_workstation.domain.orc import OrcLayout
from helpers.orc_mat_reference import reference_payload

LAYOUTS = (
    OrcLayout(block_ms=20, mic_samples=40, mic_bits=8, semg_samples=30, semg_bits=12, semg_channels=1,
              imu_rate_hz=50),
    OrcLayout(block_ms=20, mic_samples=80, mic_bits=16, semg_samples=50, semg_bits=16, semg_channels=1,
              imu_rate_hz=100),
    OrcLayout(block_ms=20, mic_samples=80, mic_bits=12, semg_samples=5, semg_bits=8, semg_channels=1,
              imu_rate_hz=25),
)


def _flags(rng: random.Random, emg: float, imu: float, new: float, yaw: float) -> int:
    """Draw record flag bits with the given probabilities."""
    return ((1 if rng.random() < emg else 0) | (2 if rng.random() < imu else 0)
            | (4 if rng.random() < new else 0) | (8 if rng.random() < yaw else 0))


def _angle(rng: random.Random) -> int:
    """Draw an angle that often sits near +/-180 so wrap-around paths are exercised."""
    return rng.choice((rng.randint(-180, 180), rng.choice((-180, -179, 179, 180))))


def make_take(rng: random.Random, layout, records: int, *, emg=0.8, imu=0.8, new=0.5, yaw=0.6,
              partial_tail=False) -> bytes:
    """Encode ``records`` stored blocks, with random gaps, flags, angles and samples."""
    out = bytearray()
    for _ in range(records):
        missing = rng.choice((0,) * 12 + (1, 2, 3, 40))
        flags = _flags(rng, emg, imu, new, yaw)
        head = (missing, rng.randint(0, 9), flags, _angle(rng), _angle(rng), _angle(rng), rng.randint(0, 300))
        if layout is None:
            out += RECORD_STRUCT.pack(*head, *(rng.randint(-128, 127) for _ in range(40)),
                                      *(rng.randint(-2048, 2047) for _ in range(60)))
        else:
            mic_n, semg_n = layout.mic_samples, layout.semg_samples
            out += RECORD6_HEAD.pack(*head, mic_n, semg_n)
            out += struct.pack(f"<{mic_n + semg_n}h", *(rng.randint(-32768, 32767) for _ in range(mic_n + semg_n)))
    if partial_tail:
        out += b"\x01\x02\x03"
    return bytes(out)


class MatBuilderEquivalenceTest(unittest.TestCase):
    """Compare the new builder with the reference on many takes."""

    def assert_same(self, raw: bytes, *, version: int, mic_rate: int, layout, reference) -> None:
        """Require identical variables from both builders."""
        expected = reference_payload(raw, version=version, mic_rate=mic_rate, layout=layout, reference=reference)
        actual = build_mat_payload(raw, version=version, mic_rate=mic_rate, layout=layout, reference=reference)
        self.assertEqual(sorted(actual), sorted(expected))
        for key, want in expected.items():
            got = actual[key]
            if isinstance(want, np.ndarray):
                self.assertEqual((got.dtype, got.shape), (want.dtype, want.shape), key)
                if want.dtype == object:
                    self.assertEqual(list(got), list(want), key)
                else:
                    self.assertTrue(np.array_equal(got, want, equal_nan=want.dtype.kind == "f"), key)
            else:
                self.assertEqual(got, want, key)

    def test_random_takes_in_every_format(self) -> None:
        """v4 ECO, v5 PRECISION and several v6 layouts, with gaps and mixed flags."""
        rng = random.Random(20261201)
        cases = [(None, 4, 2000), (None, 5, 4000)] + [(layout, 6, layout.mic_rate_hz) for layout in LAYOUTS]
        for layout, version, rate in cases:
            for seed in range(6):
                with self.subTest(layout=layout, version=version, seed=seed):
                    raw = make_take(rng, layout, rng.randint(1, 120), partial_tail=seed == 3)
                    reference = (rng.randint(-90, 90), 0, 45) if seed % 2 else None
                    self.assert_same(raw, version=version, mic_rate=rate, layout=layout, reference=reference)

    def test_edge_cases(self) -> None:
        """No sEMG, no IMU, a single IMU reading, all readings new, and one record."""
        rng = random.Random(7)
        variants = {
            "no emg": dict(emg=0.0),
            "no imu": dict(imu=0.0),
            "all new": dict(new=1.0, imu=1.0, yaw=1.0),
            "never new": dict(new=0.0, imu=1.0),
            "rare imu": dict(imu=0.03),
            "no yaw": dict(yaw=0.0),
        }
        for name, options in variants.items():
            for layout, version, rate in ((None, 4, 2000), (LAYOUTS[1], 6, LAYOUTS[1].mic_rate_hz)):
                with self.subTest(name, layout=layout):
                    raw = make_take(rng, layout, 60, **options)
                    self.assert_same(raw, version=version, mic_rate=rate, layout=layout, reference=None)
        for layout, version, rate in ((None, 5, 4000), (LAYOUTS[0], 6, LAYOUTS[0].mic_rate_hz)):
            with self.subTest("single record", layout=layout):
                raw = make_take(rng, layout, 1, imu=1.0, emg=1.0)
                self.assert_same(raw, version=version, mic_rate=rate, layout=layout, reference=None)

    def test_mixed_v6_block_sizes_are_refused(self) -> None:
        """A take whose records disagree with its layout raises instead of misreading bytes."""
        layout = LAYOUTS[0]
        other = OrcLayout(block_ms=20, mic_samples=80, mic_bits=8, semg_samples=30, semg_bits=12,
                          semg_channels=1, imu_rate_hz=50)
        raw = make_take(random.Random(1), layout, 3) + make_take(random.Random(2), other, 3)
        with self.assertRaises(ValueError):
            build_mat_payload(raw, version=6, mic_rate=layout.mic_rate_hz, layout=layout, reference=None)


if __name__ == "__main__":
    unittest.main()
