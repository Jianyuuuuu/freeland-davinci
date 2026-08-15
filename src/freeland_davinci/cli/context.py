import json
import sys
from collections.abc import Callable
from typing import TypeVar

from freeland_davinci.resolve import ResolveAdapter, Result

T = TypeVar("T")


class CLIContext:
    def __init__(self, adapter: ResolveAdapter | None = None):
        # An injected adapter is used by tests/embedders and stays in-process.
        # Normal CLI construction supervises risky Resolve workflows in a
        # disposable child so a blocked native bridge cannot freeze the CLI.
        self.supervise_resolve = adapter is None
        self.adapter = adapter or ResolveAdapter()

    def emit(self, result: Result) -> None:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))

    def run(self, action: Callable[[], T], message: str | None = None) -> None:
        try:
            self.emit(Result.ok(action(), message))
        except Exception as exc:
            self.emit(Result.from_exception(exc))
            sys.exit(1)


_context: CLIContext | None = None


def get_context() -> CLIContext:
    global _context
    if _context is None:
        _context = CLIContext()
    return _context


def set_context(context: CLIContext) -> None:
    global _context
    _context = context
