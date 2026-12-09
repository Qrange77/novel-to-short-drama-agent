from copy import deepcopy

import litellm
import pytest

from backend import model_calls
from backend.book import Problem


def test_screenplay_prompt_preserves_full_context_and_indexes_verbatim_beats():
    passage = {"id": "P002", "page": 1, "text": "The clerk counts the coins twice."}
    beat = {"text": "One dollar.", "speaker": "Clerk", "kind": "dialogue"}
    scene = {"id": "E01-S01", "beats": [beat, beat]}
    notes = [{"beat": 2, "flags": ["Same speaker repeats the same line"], "repeat_of_beat": 1}]
    packet = {
        "role": "reviewing", "run_id": "test-run", "instructions": "Review.", "source": [passage],
        "requested_context": [passage], "candidate": {"episodes": [{"scenes": [scene]}]},
        "editorial_review": {"scenes": [{"scene": scene["id"], "dialogue_in_context": [beat],
                                        "continuity_beats": [], "dialogue_notes": notes}],
                             "reveal_checks": [{"passed": False}]},
        "correction": "Cite the second beat.", "locked_scenes": [scene["id"]],
    }
    original = deepcopy(packet)
    payload = model_calls.screenplay_payload(packet)
    assert packet == original
    assert payload == {
        **{k: v for k, v in original.items() if k != "instructions"},
        "beat_index": [{"scene": scene["id"], "beat": i, "quote": beat["text"]} for i in (1, 2)],
    }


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


def test_vertex_internal_error_retries_the_request(monkeypatch):
    calls = []
    def flaky(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise litellm.InternalServerError("temporary", "vertex_ai", "test")
        return "ok"

    monkeypatch.setattr(litellm, "completion", flaky)
    monkeypatch.setattr(model_calls.time, "sleep", lambda _: None)
    assert model_calls.completion_with_backoff(model="test") == "ok"
    assert len(calls) == 2


def test_output_limit_retries_with_headroom(monkeypatch):
    from litellm import ModelResponse
    options = []
    def respond(**kwargs):
        options.append(kwargs)
        return ModelResponse(choices=[{"finish_reason": "length" if len(options) == 1 else "stop",
                                       "message": {"role": "assistant", "content": "{}"}}],
                             usage={"completion_tokens": 4096})
    monkeypatch.setattr(litellm, "completion", respond)
    monkeypatch.setenv("DRAMA_MODEL", model_calls.DEFAULT_MODEL)
    packet = {"role": "writing", "instructions": "Write.", "turn": 1}
    with pytest.raises(model_calls.OutputLimit) as truncated:
        model_calls.ChatModel()(packet)
    packet["truncated_tokens"] = truncated.value.tokens
    assert model_calls.ChatModel()(packet) == "{}"
    assert options[-1]["max_tokens"] == 8192


@pytest.mark.parametrize("source", ["http", "body", "wrapped"])
def test_vertex_schema_error_survives_in_run_activity(tmp_path, monkeypatch, caplog, source):
    import json
    import httpx
    from fastapi.testclient import TestClient
    from backend.api import create_app

    path = "generation_config.response_json_schema.properties.episodes.items"
    details = {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                         "message": "Schema rejected. " + "Additional context. " * 25,
                         "details": [{"@type": "type.googleapis.com/google.rpc.BadRequest",
                                      "fieldViolations": [{"field": path, "description": "Unsupported keyword."}]},
                                     {"reason": "INVALID_SCHEMA", "metadata": {"secret": "private-value"}}]}}
    def reject(**kwargs):
        response = httpx.Response(400, request=httpx.Request("POST", "https://example.test"),
                                  json=details) if source == "http" else None
        if source == "wrapped":
            try:
                raise ValueError("provider error")
            except ValueError as original:
                original.message = json.dumps(details)
                raise litellm.BadRequestError("Rejected", "test", "vertex_ai") from original
        raise litellm.BadRequestError("Rejected", "test", "vertex_ai", response=response,
                                      body=details["error"] if source == "body" else None)
    monkeypatch.setattr(litellm, "completion", reject)
    monkeypatch.setenv("DRAMA_MODEL", model_calls.DEFAULT_MODEL)
    with TestClient(create_app(tmp_path / "studio.sqlite")) as client:
        run = client.post("/screenplay", content="Mira shows the torn ferry ticket to the clerk at the gate.",
                          headers={"Content-Type": "text/plain", "Accept": "application/vnd.drama.run+json"}).json()
        state = client.get(f"/runs/{run['id']}/activity").json()
    assert state["status"] == "failed" and path in state["error"]
    info = state["operations"][-1]["result"]["vertex_error"]
    assert info["field_violations"] == [{"field": path, "description": "Unsupported keyword."}]
    assert info["status"] == "INVALID_ARGUMENT" and info["http_status"] == 400
    assert info["message"] == details["error"]["message"].strip()
    assert info["role"] == "writing" and info["schema"] == "plan_season"
    assert info["reason"] == "INVALID_SCHEMA" and path in caplog.text
    assert "private-value" not in str(info) + caplog.text


def test_vertex_bad_request_without_structured_response():
    from backend.vertex_errors import VertexBadRequest
    exc = litellm.BadRequestError("Invalid parameter. access_token=secret\nRequest headers: hidden",
                                  "test", "vertex_ai")
    problem = VertexBadRequest(exc, "test", "writing", {"type": "json_object"})
    assert "Invalid parameter" in str(problem)
    assert "secret" not in str(problem) and "hidden" not in str(problem.diagnostic)
