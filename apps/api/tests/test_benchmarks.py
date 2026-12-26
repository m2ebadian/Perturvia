import json

import pytest

from app.benchmarks import load_benchmarks

BENCHMARK = {"name": "demo", "version": 1, "task": "Do it.", "ground_truth": {"answer": 42}}


def write_benchmark(directory, **fields):
    (directory / "demo").mkdir()
    path = directory / "demo" / "benchmark.json"
    path.write_text(json.dumps({**BENCHMARK, **fields}), encoding="utf-8")


def test_loads_report_schema_and_ground_truth(tmp_path):
    write_benchmark(tmp_path, report_schema={"type": "object"})

    benchmark = load_benchmarks(tmp_path)["demo@1"]

    assert benchmark.report_schema == {"type": "object"}
    assert benchmark.ground_truth == {"answer": 42}


def test_rejects_missing_report_schema(tmp_path):
    write_benchmark(tmp_path)

    with pytest.raises(RuntimeError, match="No report_schema"):
        load_benchmarks(tmp_path)


def test_rejects_invalid_report_schema(tmp_path):
    write_benchmark(tmp_path, report_schema={"type": "not a type"})

    with pytest.raises(RuntimeError, match="Invalid report_schema"):
        load_benchmarks(tmp_path)
