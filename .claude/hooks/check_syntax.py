"""PostToolUse hook that reports syntax errors in edited Python files.

Runs once per file-editing tool call and compiles the file in memory, so it
never writes ``__pycache__`` entries or imports project code.
"""

import json
import sys
from pathlib import Path


def main() -> int:
    """Compile the Python file named by one hook payload.

    Returns:
        ``2`` to send a syntax error back to the assistant, otherwise ``0``.
    """
    sys.stderr.reconfigure(encoding="utf-8")
    payload = json.loads(sys.stdin.buffer.read())
    file_path = payload.get("tool_input", {}).get("file_path", "")
    path = Path(file_path)
    if path.suffix != ".py" or not path.is_file():
        return 0
    try:
        # Bytes let compile() honor the file's declared source encoding.
        compile(path.read_bytes(), file_path, "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as error:
        line = getattr(error, "lineno", None)
        print(
            f"Erro de sintaxe em {file_path}, linha {line}: {error}",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
