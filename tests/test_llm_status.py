from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.llm import ENV_PATH, LLMClient


@pytest.mark.parametrize("val", ["true", "True", "1", "yes", ' "true" ', " 'YES' "])
def test_llm_enabled_parses_accepted_values(monkeypatch: pytest.MonkeyPatch, val: str) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    monkeypatch.setenv("LLM_ENABLED", val)
    llm = LLMClient(provider="gemini")
    assert llm.enabled is True


def test_llm_defaults_enabled_when_flag_unset_and_key_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")
    monkeypatch.delenv("LLM_ENABLED", raising=False)
    llm = LLMClient(provider="gemini")
    assert llm.enabled is True


def test_env_path_is_project_root() -> None:
    assert ENV_PATH.name == ".env"
    assert ENV_PATH.parent.name.lower() == "disaster-swarm"


def test_llm_status_endpoint_never_exposes_key() -> None:
    from api.main import app, runtime

    runtime.llm.api_key = "super-secret-key-value"
    with TestClient(app) as client:
        resp = client.get("/llm/status")
        assert resp.status_code == 200
        body = resp.text
        assert "super-secret-key-value" not in body
        data = resp.json()
        assert data["key_present"] is True
        assert data["key_length"] == len("super-secret-key-value")
