"""Deterministic rating engine.

Pure computation only: no network, no database, no clock, no randomness, no LLM.
Same inputs produce a byte-identical RatingResult, forever. That property is what
makes the audit trail meaningful, and it is enforced by tests/test_boundary.py.
"""
from .models import (
    AnswerOption, Band, FrozenConfig, Group, NaTreatment, Parameter,
    ParameterAnswer, ParamState, RatingResult, RuleType, ScorecardInputs, Silo, Step,
)
from .engine import compute
from .conditions import Tri, evaluate

__all__ = [
    "AnswerOption", "Band", "FrozenConfig", "Group", "NaTreatment", "Parameter",
    "ParameterAnswer", "ParamState", "RatingResult", "RuleType", "ScorecardInputs",
    "Silo", "Step", "compute", "Tri", "evaluate",
]
