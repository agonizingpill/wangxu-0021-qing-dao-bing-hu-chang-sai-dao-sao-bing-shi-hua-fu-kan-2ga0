"""Worker dispatch for path-bound instrumented throws."""
from core.errors import DomainError
from domain.trial_throws import run_comparison


def run(conn, kind, payload):
    if kind == "compare_curling_throw":
        return run_comparison(conn, payload["tag"])
    raise DomainError(422, "Unknown ice-check worker task")
