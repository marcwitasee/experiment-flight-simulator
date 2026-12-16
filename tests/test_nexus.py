"""Offline tests for the Nexus client (no network, fake OpenAI-style client)."""

from types import SimpleNamespace

import pytest

from experiment_flight_sim import RoutingLog
from experiment_flight_sim.nexus import NexusClient, find_api_key


class _FakeResponse:
    model = "glm-5p3"
    choices = [SimpleNamespace(message=SimpleNamespace(content="hello"))]
    usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15)


def _fake_client(raising: bool = False):
    def _create(**kwargs):
        if raising:
            raise RuntimeError("nexus down")
        return _FakeResponse()

    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
    )


def test_complete_returns_text_model_and_usage():
    client = NexusClient("fw-test", client=_fake_client())
    response = client.complete([{"role": "user", "content": "hi"}])

    assert response.text == "hello"
    assert response.model == "glm-5p3"
    assert (response.prompt_tokens, response.completion_tokens,
            response.total_tokens) == (10, 5, 15)


def test_complete_logs_served_model_and_usage():
    client = NexusClient("fw-test", client=_fake_client())
    log = RoutingLog()
    client.complete([{"role": "user", "content": "hi"}], log=log, step="Parse")

    assert len(log) == 1
    entry = log.records[0]
    assert entry.step == "Parse"
    assert entry.model == "glm-5p3"  # served model, not "auto"
    assert entry.prompt_tokens == 10
    assert entry.status == "ok"


def test_failed_call_is_logged_and_reraised():
    client = NexusClient("fw-test", client=_fake_client(raising=True))
    log = RoutingLog()
    with pytest.raises(RuntimeError, match="nexus down"):
        client.complete([{"role": "user", "content": "hi"}], log=log, step="Parse")

    assert log.records[0].status == "error"
    assert "nexus down" in log.records[0].error


def test_find_api_key_from_env(monkeypatch):
    monkeypatch.setenv("FIREWORKS_API_KEY", "fw-from-env")
    assert find_api_key() == "fw-from-env"


def test_find_api_key_from_env_file(monkeypatch, tmp_path):
    monkeypatch.delenv("FIREWORKS_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("OTHER=x\nFIREWORKS_API_KEY=fw-from-file\n")
    assert find_api_key() == "fw-from-file"


def test_find_api_key_from_secrets_takes_precedence(monkeypatch):
    monkeypatch.setenv("FIREWORKS_API_KEY", "fw-from-env")
    assert find_api_key({"FIREWORKS_API_KEY": "fw-from-secrets"}) == "fw-from-secrets"


def test_from_env_uses_secrets_without_env_key(monkeypatch, tmp_path):
    monkeypatch.delenv("FIREWORKS_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # empty dir, no .env
    client = NexusClient.from_env(secrets={"FIREWORKS_API_KEY": "fw-from-secrets"})
    assert client is not None


def test_from_env_returns_none_without_key(monkeypatch, tmp_path):
    monkeypatch.delenv("FIREWORKS_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # empty dir, no .env
    assert NexusClient.from_env() is None
