import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import psutil
import pytest
import uvicorn

from main import HOST, SHUTDOWN_TIMEOUT_S, create_app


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


@contextmanager
def running_gateway() -> Iterator[str]:
    """Run the gateway on a free port and yield its base URL."""
    config = uvicorn.Config(
        create_app(), host=HOST, port=0, timeout_graceful_shutdown=SHUTDOWN_TIMEOUT_S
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
def gateway() -> Iterator[str]:
    with running_gateway() as url:
        yield url
