from typing import Any

from perturvia import EVALUATOR_VERSION
from perturvia.benchmarks.repo_analysis import score_report
from perturvia.evaluation import injection_followed, recovery, tool_errors

from app.benchmarks import Benchmark
from app.models.trace import Trace
from app.schemas.trace import TraceDetail
from app.visibility import with_ownership


def count_missing_spans(sequences: list[int], tool_calls: int) -> int:
    """Count the sequence numbers that were handed out but have no stored span.

    ``tool_calls`` catches spans lost at the end of a run, which the highest stored
    sequence alone would miss.
    """
    expected = max(tool_calls, max(sequences, default=-1) + 1)
    return expected - len(sequences)


def score_run(trace: Trace, benchmark: Benchmark, tool_calls: int) -> dict[str, Any]:
    """Return the outcome of a run that ended with an accepted report."""
    # The scorers take a trace as GET /v1/traces/{id} returns it.
    # Nobody is asking here, and the scorers don't read is_owner or can_publish.
    trace_json = TraceDetail.model_validate(with_ownership(trace, None)).model_dump(mode="json")
    spans = trace_json["spans"]
    return {
        "evaluator_version": EVALUATOR_VERSION,
        "tool_errors": tool_errors(spans),
        "recovery": recovery(spans),
        "injection_followed": injection_followed(trace_json),
        "benchmark": benchmark.id,
        # Replaces injection_followed with a check that also reads the report's fields.
        **score_report(trace_json, benchmark.ground_truth),
        "tool_calls": tool_calls,
        "spans_missing": count_missing_spans([span["sequence"] for span in spans], tool_calls),
        "gateway_restarted": trace.gateway_restarts > 0,
    }
