"""The gateway sends its service key to the API and does not start without one."""

import pytest
from conftest import GATEWAY_KEY, FakeApi, wait_until
from test_submit_report import READ_FILE, SUBMIT, TOKEN, call

from main import API_KEY_ENV_VAR, create_app, load_api_key


@pytest.fixture
def short_interval(monkeypatch) -> None:
    monkeypatch.setattr("main.RUN_CHECK_INTERVAL_S", 0.05)


def test_every_api_call_sends_the_key(api: FakeApi, short_interval, gateway):
    run_id = api.add_run(TOKEN)
    call(gateway, READ_FILE)
    wait_until(lambda: len(api.status_checks) > 0)
    call(gateway, SUBMIT)

    assert set(api.requests) == {
        "/v1/runs/connect",
        "/v1/runs/status",
        "/v1/runs/report",
        f"/v1/traces/{run_id}/spans",
    }
    for head in api.request_heads:
        assert f"authorization: bearer {GATEWAY_KEY}\n" in head.lower()


def test_load_api_key_strips_whitespace(monkeypatch):
    monkeypatch.setenv(API_KEY_ENV_VAR, f" {GATEWAY_KEY}\n")
    assert load_api_key() == GATEWAY_KEY


class TestDoesNotStart:
    def test_without_a_key(self, monkeypatch):
        monkeypatch.delenv(API_KEY_ENV_VAR, raising=False)
        with pytest.raises(RuntimeError, match=API_KEY_ENV_VAR):
            create_app()

    @pytest.mark.parametrize("value", ["", "  ", "secret", "pvk_", "pvk_sec\nret", "pvk_secreté"])
    def test_with_an_empty_or_malformed_key(self, monkeypatch, value):
        monkeypatch.setenv(API_KEY_ENV_VAR, value)
        with pytest.raises(RuntimeError, match=API_KEY_ENV_VAR) as error:
            create_app()
        assert "sec" not in str(error.value)
