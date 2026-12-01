"""Publish files atomically so a failed export never damages an existing one.

This module owns only the filesystem protocol (write beside, then replace). It
knows nothing about Qt, Bleak or the formats that callers write.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
from uuid import uuid4


@contextmanager
def atomic_destination(path: Path) -> Iterator[Path]:
    """Provide a temporary file beside ``path`` that replaces it only on success.

    The caller writes the complete new content to the yielded path. When the
    block ends without an exception, the data is flushed to disk and the
    temporary file replaces ``path`` in one step, so readers see either the
    old file or the whole new one. On any exception the temporary file is
    deleted and ``path`` is left exactly as it was.

    The temporary file lives in the destination directory because a rename is
    atomic only within one filesystem. Its name is unique per call, so two
    concurrent exports to the same destination never share a half-written file.

    Args:
        path: Final destination chosen by the user.

    Yields:
        Path of the temporary file the caller must create and fill.

    Raises:
        OSError: If the caller wrote nothing, or flushing or replacing failed.
            Exceptions raised inside the block propagate unchanged.
    """
    destination = Path(path)
    temporary = destination.with_name(f".{destination.name}.{uuid4().hex[:8]}.tmp")
    try:
        yield temporary
        # Without a flush a power loss could publish a renamed but empty file.
        with open(temporary, "rb+") as written:
            os.fsync(written.fileno())
        os.replace(temporary, destination)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise
