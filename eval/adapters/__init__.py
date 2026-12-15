"""Backends for the evaluator.

real.py: the actual integration with Person 1 (fixtures, PostgreSQL) and Person 2 (handle_turn).
mock.py: in-memory stand-ins for unit tests only. Never used for reported numbers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from eval.interfaces import AgentRunner, FixtureLoader, StateReader


@dataclass(frozen=True)
class Backend:
    name: Literal["real", "mock"]
    fixtures: FixtureLoader
    agent: AgentRunner
    state: StateReader
