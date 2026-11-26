"""PreToolUse hook that blocks AI edits to protected project files.

Runs once per file-editing tool call, reads the hook payload from stdin, and
depends only on the standard library. It protects ``uv.lock`` and the
``_backup_*`` snapshot directories; it does not inspect shell commands.
"""

import json
import os
import sys
from pathlib import Path


def protection_reason(file_path: str, project_dir: str) -> str | None:
    """Explain why a path must not be edited.

    Args:
        file_path: Absolute or project-relative path targeted by the tool.
        project_dir: Absolute path of the project root.

    Returns:
        A message when the path is protected, otherwise ``None``.
    """
    root = Path(project_dir).resolve()
    # Resolving first prevents ".." segments from disguising a protected path.
    target = (root / file_path).resolve()
    if not target.is_relative_to(root):
        return None
    parts = [part.lower() for part in target.relative_to(root).parts]
    if not parts:
        return None
    if parts[-1] == "uv.lock":
        return "uv.lock é gerado pelo uv; use 'uv lock' em vez de editar."
    if any(part.startswith("_backup_") for part in parts):
        return "Pastas _backup_* são cópias históricas e não devem mudar."
    return None


def main() -> int:
    """Evaluate one hook payload.

    Returns:
        ``2`` to block the tool call, otherwise ``0``.
    """
    sys.stderr.reconfigure(encoding="utf-8")
    payload = json.loads(sys.stdin.buffer.read())
    tool_input = payload.get("tool_input", {})
    file_path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not file_path:
        return 0
    project_dir = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    reason = protection_reason(file_path, project_dir)
    if reason is None:
        return 0
    print(f"Bloqueado: {file_path}. {reason}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
