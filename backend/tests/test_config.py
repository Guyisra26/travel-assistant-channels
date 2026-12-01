import pytest

from app.config import load_settings


def test_model_id_defaults_to_opus(monkeypatch):
    monkeypatch.delenv("MODEL_ID", raising=False)
    assert load_settings().model_id == "anthropic:claude-opus-5-5"


def test_model_id_comes_from_env(monkeypatch):
    monkeypatch.setenv("MODEL_ID", "anthropic:claude-haiku-5-5")
    assert load_settings().model_id == "anthropic:claude-haiku-5-5"


def test_database_path_has_a_default_and_can_be_overridden(monkeypatch):
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    assert load_settings().database_path == "data/app.db"
    monkeypatch.setenv("DATABASE_PATH", "/var/data/app.db")
    assert load_settings().database_path == "/var/data/app.db"


def test_cookie_secure_is_true_only_for_1_or_true(monkeypatch):
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    assert load_settings().cookie_secure is False
    for value in ["1", "true", "TRUE", "True"]:
        monkeypatch.setenv("COOKIE_SECURE", value)
        assert load_settings().cookie_secure is True
    for value in ["", "0", "false", "yes"]:
        monkeypatch.setenv("COOKIE_SECURE", value)
        assert load_settings().cookie_secure is False


@pytest.mark.parametrize(
    ("name", "field"),
    [
        ("SLACK_BOT_TOKEN", "slack_bot_token"), ("SLACK_SIGNING_SECRET", "slack_signing_secret"), ("SESSION_SECRET", "session_secret"),
        ("SERPAPI_API_KEY", "serpapi_api_key"),
    ],
)
def test_secrets_come_from_env_and_empty_means_unset(monkeypatch, name, field):
    monkeypatch.delenv(name, raising=False)
    assert getattr(load_settings(), field) is None
    monkeypatch.setenv(name, "")
    assert getattr(load_settings(), field) is None
    monkeypatch.setenv(name, "value-from-env")
    assert getattr(load_settings(), field) == "value-from-env"
