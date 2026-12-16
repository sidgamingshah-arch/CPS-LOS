"""The eval harness.

Every analyst decision is already a label: the AI recommended an option, a person
either agreed or chose a different one, and both are stored. This package turns
those into measurements, and turns the measurements into a gate that blocks a
prompt or config change from being promoted when it makes the recommendations
worse.

TWO THINGS THIS HARNESS REFUSES TO PRETEND.

**Agreement measured on labels the reviewer produced after seeing the
recommendation is contaminated.** If the analyst read "option B, confidence 0.91"
before deciding, then agreement partly measures the model agreeing with itself.
That is not a reason to skip the measurement -- it is the only data that exists
at the start -- but it is a reason to report it separately from labels a reviewer
produced blind, and to say so on the face of the report rather than in a footnote.
`blind_reviewed` is therefore a property of each label, and every metric is
reported twice: over all labels, and over the blind subset alone.

**Per-parameter agreement can look fine while the rating still moves.** A model
that is one option off on three parameters in the same silo can shift the final
grade further than one that is wildly wrong on a parameter carrying 5% weight.
So the harness reports notch impact -- the difference between the rating the AI's
answers produce and the rating the analyst's answers produce -- and the gate
watches that as well as agreement.

The harness measures what is stored. Re-running a candidate prompt over published
cases is shadow mode, which is not built; the gate compares one stored report
against another.
"""
from .models import (
    Comparison, EvalReport, Label, Outcome, ParameterMetrics, Totals,
)
from .metrics import build_report, compare_reports

__all__ = [
    "Comparison", "EvalReport", "Label", "Outcome", "ParameterMetrics",
    "Totals", "build_report", "compare_reports",
]
