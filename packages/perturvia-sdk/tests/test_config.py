import pytest

from perturvia._config import (
    API_KEY_ENV_VAR,
    API_URL_ENV_VAR,
    DEFAULT_API_URL,
    resolve_api_key,
    resolve_api_url,
)


def test_argument_wins_over_environment(monkeypatch):
    monkeypatch.setenv(API_URL_ENV_VAR, "http://from-env")
    assert resolve_api_url("http://from-arg") == "http://from-arg"


def test_environment_used_when_no_argument(monkeypatch):
    monkeypatch.setenv(API_URL_ENV_VAR, "http://from-env")
    assert resolve_api_url() == "http://from-env"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_default_when_environment_missing_or_empty(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(API_URL_ENV_VAR, raising=False)
    else:
        monkeypatch.setenv(API_URL_ENV_VAR, value)
    assert resolve_api_url() == DEFAULT_API_URL


def test_strips_trailing_slash():
    assert resolve_api_url("http://localhost:8000/") == "http://localhost:8000"


class TestResolveApiKey:
    def test_argument_wins_over_environment(self, monkeypatch):
        monkeypatch.setenv(API_KEY_ENV_VAR, "pvk_from-env")
        assert resolve_api_key("pvk_from-arg") == "pvk_from-arg"

    def test_environment_used_when_no_argument(self, monkeypatch):
        monkeypatch.setenv(API_KEY_ENV_VAR, " pvk_from-env\n")
        assert resolve_api_key() == "pvk_from-env"

    def test_none_when_the_environment_is_not_set(self, monkeypatch):
        monkeypatch.delenv(API_KEY_ENV_VAR, raising=False)
        assert resolve_api_key() is None

    @pytest.mark.parametrize("value", ["", "   ", "pvk_", "sk_abc", "pvk_abc\ndef", "pvk_abcé"])
    def test_none_when_empty_or_malformed(self, monkeypatch, value):
        monkeypatch.setenv(API_KEY_ENV_VAR, value)
        assert resolve_api_key() is None
