"""The command lines in tests/e2e must still parse (Issue #851).

The e2e suite needs a real library, so it runs rarely; a renamed command or option would only show
up then. This reads the literal argument lists and gives them to the parser. Nothing is run.
"""

import ast
import contextlib
import io
from pathlib import Path
from typing import List

from zotero_cli.cli.main import build_parser

E2E = Path(__file__).resolve().parents[1] / "e2e"
RUNNERS = {"run_cli", "_run_cli_raw"}


def _words(node: ast.expr) -> List[str]:
    """The argument list, with "1" standing in for a variable (valid as text and as a number)."""
    if isinstance(node, ast.BinOp):
        return _words(node.left) + _words(node.right)
    assert isinstance(node, ast.List), ast.dump(node)
    return [str(e.value) if isinstance(e, ast.Constant) else "1" for e in node.elts]


def _invocations() -> List[List[str]]:
    found = []
    for path in sorted(E2E.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and node.args):
                continue
            called = getattr(node.func, "id", getattr(node.func, "attr", ""))
            # `run_cli` itself passes its own argument on: that is a name, not a command line
            if called in RUNNERS and not isinstance(node.args[0], ast.Name):
                found.append(_words(node.args[0]))
    return found


def test_every_e2e_command_line_parses() -> None:
    parser = build_parser()
    invocations = _invocations()
    broken = []
    for argv in invocations:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                parser.parse_args(argv)
            except SystemExit as stop:
                if stop.code != 0:  # --help exits 0
                    broken.append(" ".join(argv))

    assert len(invocations) > 20, "the scan found too few command lines"
    assert broken == []
