from copy import deepcopy

import litellm
import pytest

from backend import model_calls
from backend.book import Problem


def test_screenplay_prompt_keeps_addressable_evidence_and_the_full_retry_packet():
    passage = {"id": "P002", "page": 1, "text": "The clerk counts the coins twice."}
    beat = {"text": "One dollar.", "speaker": "Clerk", "kind": "dialogue"}
    scene = {"id": "E01-S01", "beats": [beat, beat]}
    notes = [{"beat": 2, "flags": ["Same speaker repeats the same line"], "repeat_of_beat": 1}]
    packet = {
        "role": "reviewing", "instructions": "Review.", "source": [passage],
        "requested_context": [passage], "candidate": {"episodes": [{"scenes": [scene]}]},
        "editorial_review": {"scenes": [{"scene": scene["id"], "dialogue_in_context": [beat],
                                        "continuity_beats": [], "dialogue_notes": notes}],
                             "reveal_checks": [{"passed": False}]},
        "correction": "Cite the second beat.", "locked_scenes": [scene["id"]],
    }
    original = deepcopy(packet)
    payload = model_calls.screenplay_payload(packet)
    assert packet == original
    assert payload["source"] == [passage] and payload["requested_passage_ids"] == ["P002"]
    assert "requested_context" not in payload
    assert payload["candidate"]["episodes"][0]["scenes"][0]["beats"] == [
        {**beat, "beat": 1}, {**beat, "beat": 2}]
    assert payload["editorial_review"] == {"scenes": [{"scene": scene["id"], "dialogue_notes": notes}],
                                         "reveal_checks": [{"passed": False}]}
    assert payload["correction"] == packet["correction"] and payload["locked_scenes"] == packet["locked_scenes"]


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
