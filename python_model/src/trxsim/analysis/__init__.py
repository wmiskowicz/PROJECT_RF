"""Analytic budget engine (pure functions, no Qt).

Main entry points: :func:`compute_budget` and :func:`evaluate` (requirements).
"""

from trxsim.analysis.budget import compute_budget
from trxsim.analysis.requirements import evaluate, load_requirements

__all__ = ["compute_budget", "evaluate", "load_requirements"]
