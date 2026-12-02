"""Tiresias Workstation desktop application package.

The package exposes its semantic version while keeping application startup in
``tiresias_workstation.main`` and ``tiresias_workstation.__main__``.
"""

import logging

__version__ = "0.1.0"

# Library convention: stay silent unless the application (main.py, through
# tiresias_workstation.diagnostics) attaches a handler.
logging.getLogger(__name__).addHandler(logging.NullHandler())
