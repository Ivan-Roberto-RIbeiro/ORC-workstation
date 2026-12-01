"""Decimal input that reads a dot and a comma as the same decimal separator.

This module owns only the Qt widget behavior for typed decimals. It holds no
application state and knows nothing about the screens that use it.
"""

from __future__ import annotations

from PySide6.QtCore import QLocale
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QDoubleSpinBox, QWidget


class LenientDoubleSpinBox(QDoubleSpinBox):
    """``QDoubleSpinBox`` whose typed text is read the same on every system language.

    With a Brazilian Portuguese system locale Qt treats ``.`` as a thousands
    separator, so typing ``0.5`` produced 5 and ``2.5`` produced 25. The box
    uses the C locale for display (always a dot, no thousands separator) and
    converts a typed comma to a dot before Qt parses it, so ``0.5`` and ``0,5``
    both mean one half.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        """Create the box with the C locale and no thousands separator.

        Args:
            parent: Optional owning widget.
        """
        super().__init__(parent)
        self.setLocale(QLocale.c())

    def validate(self, text: str, pos: int) -> tuple[QValidator.State, str, int]:
        """Validate typed text after turning a decimal comma into a dot.

        Args:
            text: Text currently in the editor.
            pos: Cursor position within ``text``.

        Returns:
            Qt's validation state, the normalized text and the cursor position.
        """
        return super().validate(text.replace(",", "."), pos)

    def valueFromText(self, text: str) -> float:  # noqa: N802 (Qt override name)
        """Convert editor text to a number, accepting a decimal comma.

        Args:
            text: Text shown in the editor, possibly with prefix and suffix.

        Returns:
            Parsed value in the box's own unit.
        """
        return super().valueFromText(text.replace(",", "."))
