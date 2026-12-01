"""Re-express ORC orientations relative to a captured pose, without Qt or codecs.

The DK reports Z-Y-X Euler angles in degrees: ``R = Rz(yaw) Ry(pitch) Rx(roll)``,
mapping board axes to a world frame whose Z axis is vertical. Subtracting those
angles axis by axis mixes them whenever the board is not level, so the reference
is applied to the rotation itself.
"""

import math

Angles = tuple[float, float, float]
Matrix = tuple[tuple[float, float, float], ...]

# A board whose normal is closer to horizontal than vertical (45 degrees) is upright.
_UPRIGHT_LIMIT = math.cos(math.radians(45))
# Below this horizontal component pitch is +/-90 degrees and roll/yaw merge.
_SINGULAR_LIMIT = 1e-6


def wrap_degrees(angle: float) -> float:
    """Return the equivalent angle in ``[-180, 180]``, leaving that range untouched.

    Args:
        angle: Degrees, at most one full turn outside the target range.
    """
    if angle > 180:
        return angle - 360
    if angle < -180:
        return angle + 360
    return angle


def _multiply(a: Matrix, b: Matrix) -> Matrix:
    """Multiply two 3x3 matrices."""
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def _transpose(a: Matrix) -> Matrix:
    """Return the transpose, which inverts a rotation."""
    return tuple(zip(*a))


def _heading(radians: float) -> Matrix:
    """Return a rotation about the vertical axis."""
    c, s = math.cos(radians), math.sin(radians)
    return ((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0))


def _rotation(angles: Angles) -> Matrix:
    """Build the board-to-world rotation of pitch, roll and yaw in degrees."""
    pitch, roll, yaw = (math.radians(value) for value in angles)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cr, sr = math.cos(roll), math.sin(roll)
    lateral = ((cp, 0.0, sp), (0.0, 1.0, 0.0), (-sp, 0.0, cp))
    forward = ((1.0, 0.0, 0.0), (0.0, cr, -sr), (0.0, sr, cr))
    return _multiply(_heading(yaw), _multiply(lateral, forward))


def _angles(rotation: Matrix) -> Angles:
    """Extract pitch, roll and yaw in degrees with the firmware's singularity rule."""
    horizontal = math.hypot(rotation[2][1], rotation[2][2])
    pitch = math.atan2(-rotation[2][0], horizontal)
    if horizontal < _SINGULAR_LIMIT:
        roll, yaw = 0.0, math.atan2(-rotation[0][1], rotation[1][1])
    else:
        roll = math.atan2(rotation[2][1], rotation[2][2])
        yaw = math.atan2(rotation[1][0], rotation[0][0])
    return math.degrees(pitch), math.degrees(roll), math.degrees(yaw)


def relative_angles(angles: Angles, reference: Angles) -> Angles:
    """Express an orientation as the movement away from a reference pose.

    Yaw is the turn about the vertical axis; pitch and roll are rotations about
    two horizontal axes fixed at the reference pose. The forward (roll) axis is
    the board normal when the board is upright (as worn on the neck), otherwise
    the board X axis, which matches the DK's own zero button for a flat board.
    Pitch and roll exchange places if the upright board faces sideways relative
    to the wearer, and change sign if it faces backwards.

    Args:
        angles: Current ``(pitch, roll, yaw)`` in degrees from the DK.
        reference: ``(pitch, roll, yaw)`` in degrees that must read as zero.

    Returns:
        Relative ``(pitch, roll, yaw)`` in degrees; pitch within +/-90 and the
        others within +/-180.
    """
    start = _rotation(reference)
    axis = 2 if abs(start[2][2]) < _UPRIGHT_LIMIT else 0
    heading = _heading(math.atan2(start[1][axis], start[0][axis]))
    movement = _multiply(_rotation(angles), _transpose(start))
    return _angles(_multiply(_transpose(heading), _multiply(movement, heading)))
