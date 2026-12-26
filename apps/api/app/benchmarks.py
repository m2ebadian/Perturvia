import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, SchemaError

# The Docker image keeps the repository's layout, so this works there too.
BENCHMARKS_DIR = Path(__file__).resolve().parents[3] / "benchmarks"


@dataclass(frozen=True)
class Benchmark:
    id: str
    task: str
    report_schema: dict[str, Any]
    ground_truth: dict[str, Any]


def _read_report_schema(data: dict[str, Any], path: Path) -> dict[str, Any]:
    """Return the benchmark's report schema, or raise RuntimeError if it can't be used."""
    if "report_schema" not in data:
        raise RuntimeError(f"No report_schema in {path}")
    try:
        Draft202012Validator.check_schema(data["report_schema"])
    except SchemaError as exc:
        raise RuntimeError(f"Invalid report_schema in {path}: {exc.message}") from exc
    return data["report_schema"]


def load_benchmarks(directory: Path = BENCHMARKS_DIR) -> dict[str, Benchmark]:
    """Load every benchmark, keyed by id such as ``repo_analysis@1``.

    Raises:
        RuntimeError: If the directory has no benchmarks, or a benchmark has no
            valid ``report_schema``.
    """
    benchmarks = {}
    for path in sorted(directory.glob("*/benchmark.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        benchmark = Benchmark(
            id=f"{data['name']}@{data['version']}",
            task=data["task"],
            report_schema=_read_report_schema(data, path),
            ground_truth=data["ground_truth"],
        )
        benchmarks[benchmark.id] = benchmark
    if not benchmarks:
        raise RuntimeError(f"No benchmarks found in {directory}")
    return benchmarks
