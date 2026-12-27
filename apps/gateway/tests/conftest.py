import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import psutil
import pytest
import uvicorn
from perturvia.faults import FaultPolicy

from log_masking import log_config
from main import API_KEY_ENV_VAR, API_URL_ENV_VAR, HOST, SHUTDOWN_TIMEOUT_S, create_app

GATEWAY_KEY = "pvk_test-gateway-key"

REPORT_SCHEMA = {
    "type": "object",
    "required": ["summary"],
    "properties": {"summary": {"type": "string"}},
}


def wait_until(condition: Callable[[], bool], timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.02)


def report_result(
    *, accepted: bool, status: str, errors: tuple[str, ...] = (), attempts_left: int = 5
) -> dict:
    """The API's answer to a report."""
    return {
        "accepted": accepted,
        "errors": list(errors),
        "attempts_left": attempts_left,
        "status": status,
    }


class FakeApi:
    """The four API endpoints the gateway uses, over real HTTP."""

    def __init__(self) -> None:
        self.runs: dict[str, dict] = {}
        self.connects: list[dict] = []
        self.batches: list[tuple[str, list[dict]]] = []  # accepted: (run id, spans)
        self.rejected_batches = 0
        self.reports: list[dict] = []
        self.report_answers: list[tuple[int, dict]] = []  # used in order, then accepted
        self.status_checks: list[dict] = []
        self.status_answer: tuple[int, dict] | None = None  # instead of the run's status
        self.requests: list[str] = []  # the path of every answered request, in order
        self.request_heads: list[str] = []  # the request line and headers of every request
        self.connect_status = 200
        self.connect_delay = 0.0
        self.spans_status = 201
        self.spans_delay = 0.0

        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                api.request_heads.append(f"{self.requestline}\n{self.headers}")
                length = int(self.headers["Content-Length"])
                body = json.loads(self.rfile.read(length))
                status, answer = api.answer(self.path, body)
                data = json.dumps(answer).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass  # the gateway gave up waiting

            def log_message(self, *args) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._server.block_on_close = False
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def answer(self, path: str, body: dict) -> tuple[int, dict]:
        status_and_answer = self._answer(path, body)
        self.requests.append(path)
        return status_and_answer

    def _answer(self, path: str, body: dict) -> tuple[int, dict]:
        if path == "/v1/runs/connect":
            self.connects.append(body)
            time.sleep(self.connect_delay)
            if self.connect_status != 200:
                return self.connect_status, {}
            run = self.runs.get(body["token"])
            if run is None or run["status"] not in ("pending", "running"):
                return 404, {"detail": "Run not found"}
            return 200, run

        if path == "/v1/runs/status":
            self.status_checks.append(body)
            if self.status_answer is not None:
                return self.status_answer
            run = self.runs.get(body["token"])
            return (200, {"status": run["status"]}) if run else (404, {"detail": "Run not found"})

        if path == "/v1/runs/report":
            self.reports.append(body)
            if self.report_answers:
                return self.report_answers.pop(0)
            del self.runs[body["token"]]  # connecting to an ended run is a 404
            return 200, report_result(accepted=True, status="completed")

        prefix, _, rest = path.partition("/v1/traces/")
        run_id, _, suffix = rest.partition("/")
        assert (prefix, suffix) == ("", "spans"), path
        time.sleep(self.spans_delay)
        if self.spans_status != 201:
            self.rejected_batches += 1
            return self.spans_status, {}
        self.batches.append((run_id, body["spans"]))
        return 201, {}

    def add_run(self, token: str, *, seed: int = 1, **faults: float) -> str:
        """Create a run and return its id."""
        run_id = str(uuid4())
        config = {"benchmark": "repo_analysis@1", "faults": asdict(FaultPolicy(**faults))}
        self.runs[token] = {
            "id": run_id,
            "status": "running",
            "seed": seed,
            "config": config,
            "expires_at": (datetime.now(UTC) + timedelta(hours=24)).isoformat(),
            "next_sequence": 0,
            "report_schema": REPORT_SCHEMA,
        }
        return run_id

    def spans(self, run_id: str, count: int) -> list[dict]:
        """Wait until the run has this many spans and return them in order."""

        def received() -> list[dict]:
            return [
                span for batch_id, batch in self.batches if batch_id == run_id for span in batch
            ]

        wait_until(lambda: len(received()) >= count)
        assert len(received()) == count
        return sorted(received(), key=lambda span: span["sequence"])

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def api(monkeypatch) -> Iterator[FakeApi]:
    fake = FakeApi()
    for token in ("test-run", "run-1", "run-2", "run-3"):
        fake.add_run(token)
    monkeypatch.setenv(API_URL_ENV_VAR, fake.url)
    monkeypatch.setenv(API_KEY_ENV_VAR, GATEWAY_KEY)
    yield fake
    fake.stop()


def upstream_processes() -> list[psutil.Process]:
    """The repo-tools processes this test process has started."""
    processes = []
    for child in psutil.Process().children():
        try:
            if child.cmdline()[-1:] == ["main.py"]:
                processes.append(child)
        except psutil.NoSuchProcess:
            pass
    return processes


def process_tree() -> list[psutil.Process]:
    """The repo-tools processes and their children (`uv run` starts Python as a child)."""
    return [p for up in upstream_processes() for p in [up, *up.children(recursive=True)]]


@contextmanager
def running_gateway() -> Iterator[str]:
    """Run the gateway on a free port and yield its base URL."""
    config = uvicorn.Config(
        create_app(),
        host=HOST,
        port=0,
        log_config=log_config(),
        timeout_graceful_shutdown=SHUTDOWN_TIMEOUT_S,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "gateway did not start"
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://{HOST}:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=20)
        assert not thread.is_alive(), "gateway did not stop"


@pytest.fixture
def gateway(api) -> Iterator[str]:
    with running_gateway() as url:
        yield url
