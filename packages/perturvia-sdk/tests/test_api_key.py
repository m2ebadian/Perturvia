"""Every request sends the API key, and without a key the SDK sends nothing."""

import logging
from uuid import uuid4

import pytest
from conftest import API_KEY

import perturvia
from perturvia._config import API_KEY_ENV_VAR


def trace_and_evaluate() -> None:
    with perturvia.run("task") as run:
        with perturvia.span("read_file", kind="tool"):
            pass
    perturvia.evaluate(run.trace_id)


def test_every_request_sends_the_key(fake_api):
    fake_api.response_json = {"spans": [], "final_output": None}

    trace_and_evaluate()

    sent = {(r.method, r.url.path.rsplit("/", 1)[-1]) for r in fake_api.requests}
    assert {("POST", "traces"), ("POST", "spans"), ("PUT", "outcome")} <= sent
    assert {"PATCH", "GET"} <= {r.method for r in fake_api.requests}
    for request in fake_api.requests:
        assert request.headers["Authorization"] == f"Bearer {API_KEY}"


def test_uses_the_key_from_the_environment(fake_api, monkeypatch):
    monkeypatch.setenv(API_KEY_ENV_VAR, "pvk_from-env")
    perturvia.init("http://perturvia.test")

    with perturvia.run("task"):
        pass

    assert len(fake_api.requests) == 3  # start, spans, finish
    for request in fake_api.requests:
        assert request.headers["Authorization"] == "Bearer pvk_from-env"


class TestWithoutAKey:
    @pytest.fixture
    def api(self, fake_api, monkeypatch, caplog):
        """The SDK set up again, this time without a key."""
        monkeypatch.delenv(API_KEY_ENV_VAR, raising=False)
        with caplog.at_level(logging.WARNING, logger="perturvia"):
            perturvia.init("http://perturvia.test")
        return fake_api

    def test_agent_code_runs_with_one_warning_and_no_requests(self, api, caplog):
        with perturvia.run("task") as run:
            with perturvia.span("read_file", kind="tool") as span:
                span.set_attribute("tool.arguments", "{}")
                result = "tool result"
            run.final_output = result

        assert run.final_output == "tool result"
        assert api.requests == []
        # init() ran in the fixture, so its warning belongs to the setup phase.
        records = caplog.get_records("setup") + caplog.get_records("call")
        [record] = [r for r in records if r.name.startswith("perturvia")]
        assert API_KEY_ENV_VAR in record.getMessage()

    def test_exceptions_from_the_agent_still_propagate(self, api):
        with pytest.raises(ValueError, match="agent crashed"):
            with perturvia.run("task"):
                raise ValueError("agent crashed")

        assert api.requests == []

    def test_evaluate_raises(self, api):
        with pytest.raises(RuntimeError, match=API_KEY_ENV_VAR):
            perturvia.evaluate(uuid4())

        assert api.requests == []


def test_a_malformed_key_is_never_logged(fake_api, caplog):
    with caplog.at_level(logging.DEBUG):
        perturvia.init("http://perturvia.test", api_key="pvk_secret\nvalue")
        with perturvia.run("task"):
            pass

    assert fake_api.requests == []
    assert "secret" not in caplog.text
