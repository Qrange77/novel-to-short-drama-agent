"""Shared Vertex AI configuration for editorial and production roles."""
import json
import os
import random
import time

import litellm
from google.auth.exceptions import DefaultCredentialsError

from .book import Problem
from .review_repair import ReviewPatch


DEFAULT_MODEL = "vertex_ai/gemini-3.5-flash-lite"


def screenplay_payload(packet):
    """Build the model's view without changing the full packet used for validation and retries."""
    payload = {k: v for k, v in packet.items() if k not in ("instructions", "run_id", "truncated_tokens")}
    selected = payload.pop("requested_context", [])
    if selected:
        # read_source selects passages (including neighbors) already present in source.
        payload["requested_passage_ids"] = [p["id"] for p in selected]

    report = payload.get("editorial_review")
    if report and payload.get("candidate"):
        # Lines, neighboring cues and action text are all present in the candidate's beats.
        # Keep computed flags, timing, directions, pacing, reveal checks and episode bridges.
        payload["editorial_review"] = {
            **report, "scenes": [
                {k: v for k, v in scene.items() if k not in ("dialogue_in_context", "continuity_beats")}
                for scene in report["scenes"]
            ],
        }
    if packet["role"] == "reviewing":
        if packet.get("review_repair"):
            full_review = [s for s in packet["schemas"] if s["properties"]["action"]["const"] == "review"]
            payload["schemas"] = [ReviewPatch.model_json_schema(), *full_review]
        season = packet["candidate"]
        episodes = []
        for episode in season["episodes"]:
            scenes = []
            for scene in episode["scenes"]:
                beats = [{**beat, "beat": i} for i, beat in enumerate(scene["beats"], 1)]
                scenes.append({**scene, "beats": beats})
            episodes.append({**episode, "scenes": scenes})
        payload["candidate"] = {**season, "episodes": episodes}
    return payload


def completion_with_backoff(**kwargs):
    for attempt in range(4):
        try:
            return litellm.completion(**kwargs, num_retries=0)
        except (litellm.RateLimitError, litellm.InternalServerError, litellm.ServiceUnavailableError) as exc:
            if attempt == 3:
                if not isinstance(exc, litellm.RateLimitError):
                    raise Problem("Vertex AI returned a server error after four attempts. Try again from the saved step.", 503) from exc
                raise Problem("Vertex AI is busy or rate-limited. Check model quota and try again.", 503) from exc
            time.sleep(2 ** (attempt + 1) + random.uniform(0, 1))


class OutputLimit(Problem):
    """The provider explicitly reported a truncated screenplay reply."""

    def __init__(self, tokens):
        super().__init__("Vertex AI reached the output token limit before finishing the JSON action.", 422)
        self.tokens = tokens


class ChatModel:
    def __init__(self):
        self.model = os.getenv("DRAMA_MODEL") or os.getenv("NBA_RESEARCH_MODEL") or DEFAULT_MODEL

    def __call__(self, packet):
        instructions = packet["instructions"]
        screenplay = packet.get("role") in ("writing", "reviewing")
        if screenplay:
            payload = screenplay_payload(packet)
        else:
            payload = {k: v for k, v in packet.items() if k != "instructions"}
        if packet.get("role") == "reviewing":
            instructions += (
                '\nFor evidence use {"scene":scene.id,"beat":beat.beat,"quote":beat.text} from the candidate. '
                'Copy the full text verbatim. Put same-scene evidence in each non-source findings[i].evidence, '
                'even when audits already cite it. For continuity include '
                'the earlier and conflicting beats. Use the same citation format for audits, story_turns and line_readings. '
                'When requesting revisions cite the specific issue and repair; when accepting '
                'include all four audits and a spoken line reading if the draft has speech.'
                ' Inspect each episode against its runtime; a long scene consisting only of a short '
                'speech and a single gesture needs playable story business. Check the opening establishes '
                'the relationship and stakes, and the final episode dramatizes a meaningful consequence.'
            )
            if packet.get("runtime_estimate"):
                sections = len(packet["runtime_estimate"]["sections"])
                instructions += f" For accept, cover all {sections} timing sections in story_turns, numbered 1 through {sections}."
            if packet.get("review_repair"):
                instructions += (
                    " For repair_review, return one item per target number. Select supporting beats using "
                    "{scene,beat}; the server loads their exact text. For findings, cite the specified scene. "
                    "For continuity, include the earlier and conflicting beats. For story_turns, also supply "
                    "change explaining what is dramatized. If the evidence does not support your prior judgment, "
                    "return a full review with your revised decision and findings."
                )
        if (packet.get("role") == "writing" and packet.get("turn") == 0
                and not packet.get("base_script") and not packet.get("season_plan")):
            payload["schemas"] = [schema for schema in packet["schemas"]
                                  if schema["properties"]["action"]["const"] == "plan_season"]
            instructions += (
                '\nBegin with {"action":"plan_season","episodes":[...]}. '
                'Put the episode objects directly in this array, one per requested episode in order. '
                'Use passage IDs from source for sources. Return the populated object, without a tool-call wrapper.'
            )
        messages = [
            {"role": "system", "content": instructions + " Return one JSON object."},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False,
                                                  separators=(",", ":") if screenplay else None)},
        ]
        try:
            options = {}
            if screenplay and packet.get("truncated_tokens"):
                limit = litellm.get_model_info(self.model).get("max_output_tokens") if self.model == DEFAULT_MODEL else None
                if limit:
                    options["max_tokens"] = min(limit, packet["truncated_tokens"] * 2)
            response = completion_with_backoff(model=self.model, vertex_location="global",
                                               messages=messages, timeout=40, **options,
                                               response_format={"type": "json_object"})
            choice = response.choices[0]
            if screenplay and choice.finish_reason in ("length", "MAX_TOKENS"):
                raise OutputLimit(getattr(getattr(response, "usage", None), "completion_tokens", 0) or 0)
            content = choice.message.content
        except Problem:
            raise
        except (DefaultCredentialsError, litellm.AuthenticationError, litellm.PermissionDeniedError) as exc:
            raise Problem("Check Google Cloud application-default credentials and Vertex AI permissions.", 503) from exc
        except (litellm.APIConnectionError, litellm.Timeout) as exc:
            raise Problem("Cannot reach Vertex AI or Google authentication. Check network access and retry.", 503) from exc
        except (IndexError, TypeError, AttributeError) as exc:
            raise Problem("Vertex AI returned an unreadable response.", 502) from exc
        except Exception as exc:
            # Providers expose different error classes; avoid returning their payloads to the browser.
            raise Problem(f"Vertex AI request failed ({type(exc).__name__}). Check credentials, project and model access.", 502) from exc
        if not isinstance(content, str) or not content.strip():
            raise Problem("Vertex AI returned no editorial action.", 502)
        return content
