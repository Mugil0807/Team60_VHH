"""Host Python often has no psycopg (see docs/runbook.md). Skip Person 1's DB tests
at collection time; they still run in Docker and in GitHub Actions."""

from __future__ import annotations

collect_ignore: list[str] = []
try:
    import psycopg  # noqa: F401
except ImportError:
    collect_ignore += [
        "test_write_tools.py",
        "test_reset_and_migrations.py",
        "test_concurrency.py",
    ]
