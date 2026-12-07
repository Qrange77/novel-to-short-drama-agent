import litellm
import pytest

from backend import model_calls
from backend.book import Problem


def test_reference_model_and_override_order(monkeypatch):
    monkeypatch.delenv("DRAMA_MODEL", raising=False)
    monkeypatch.delenv("NBA_RESEARCH_MODEL", raising=False)
    assert model_calls.ChatModel().model == "vertex_ai/gemini-3.5-flash-lite"
    monkeypatch.setenv("NBA_RESEARCH_MODEL", "vertex_ai/reference")
    assert model_calls.ChatModel().model == "vertex_ai/reference"
    monkeypatch.setenv("DRAMA_MODEL", "vertex_ai/drama")
    assert model_calls.ChatModel().model == "vertex_ai/drama"


def test_rate_limit_retries_only_the_model_call(monkeypatch):
    delays = []
    calls = []

    def busy(**kwargs):
        calls.append(kwargs)
        raise litellm.RateLimitError("test capacity", "vertex_ai", "test")

    monkeypatch.setattr(litellm, "completion", busy)
    monkeypatch.setattr(model_calls.time, "sleep", delays.append)
    monkeypatch.setattr(model_calls.random, "uniform", lambda a, b: 0.25)
    with pytest.raises(Problem, match="rate-limited"):
        model_calls.completion_with_backoff(model="test", messages=[])
    assert len(calls) == 4 and all(c["num_retries"] == 0 for c in calls)
    assert delays == [2.25, 4.25, 8.25]
