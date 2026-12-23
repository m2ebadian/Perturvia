import json
from dataclasses import dataclass
from pathlib import Path

# The Docker image keeps the repository's layout, so this works there too.
BENCHMARKS_DIR = Path(__file__).resolve().parents[3] / "benchmarks"


@dataclass(frozen=True)
class Benchmark:
    id: str
    task: str


def load_benchmarks(directory: Path = BENCHMARKS_DIR) -> dict[str, Benchmark]:
    """Load every benchmark, keyed by id such as ``repo_analysis@1``.

    Raises:
        RuntimeError: If the directory has no benchmarks.
    """
    benchmarks = {}
    for path in sorted(directory.glob("*/benchmark.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        benchmark = Benchmark(id=f"{data['name']}@{data['version']}", task=data["task"])
        benchmarks[benchmark.id] = benchmark
    if not benchmarks:
        raise RuntimeError(f"No benchmarks found in {directory}")
    return benchmarks
