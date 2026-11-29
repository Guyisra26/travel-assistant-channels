from app.config import load_settings


def test_model_id_defaults_to_opus(monkeypatch):
    monkeypatch.delenv("MODEL_ID", raising=False)
    assert load_settings().model_id == "anthropic:claude-opus-5-5"


def test_model_id_comes_from_env(monkeypatch):
    monkeypatch.setenv("MODEL_ID", "anthropic:claude-haiku-5-5")
    assert load_settings().model_id == "anthropic:claude-haiku-5-5"
