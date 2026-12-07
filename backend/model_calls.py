"""Shared Vertex AI configuration for editorial and production roles."""
import json
import os
import random
import time

import litellm
from google.auth.exceptions import DefaultCredentialsError

from .book import Problem


DEFAULT_MODEL = "vertex_ai/gemini-3.5-flash-lite"


def completion_with_backoff(**kwargs):
    for attempt in range(4):
        try:
            return litellm.completion(**kwargs, num_retries=0)
        except litellm.RateLimitError as exc:
            if attempt == 3:
                raise Problem("Vertex AI is busy or rate-limited. Check model quota and try again.", 503) from exc
            time.sleep(2 ** (attempt + 1) + random.uniform(0, 1))


class ChatModel:
    def __init__(self):
        self.model = os.getenv("DRAMA_MODEL") or os.getenv("NBA_RESEARCH_MODEL") or DEFAULT_MODEL

    def __call__(self, packet):
        instructions = packet["instructions"]
        payload = {k: v for k, v in packet.items() if k != "instructions"}
        if packet.get("role") == "reviewing":
            instructions += (
                '\nFor each finding copy at least one evidence object from beat_index in the same scene '
                'as finding.scene. For continuity include the earlier and conflicting beats. '
                'For revise, cite each local issue in the affected scene. For accept, use exact beat_index objects for audits, story_turns and line_readings. '
                'When requesting revisions cite the specific issue and repair; when accepting '
                'include all four audits and a spoken line reading if the draft has speech.'
                ' Inspect each episode against its runtime; a long scene consisting only of a short '
                'speech and a single gesture needs playable story business. Check the opening establishes '
                'the relationship and stakes, and the final episode dramatizes a meaningful consequence.'
            )
            payload["beat_index"] = [
                {"scene": scene["id"], "beat": i, "quote": beat["text"]}
                for episode in packet["candidate"]["episodes"] for scene in episode["scenes"]
                for i, beat in enumerate(scene["beats"], 1)]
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
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        try:
            response = completion_with_backoff(model=self.model, vertex_location="global",
                                               messages=messages, timeout=40,
                                               response_format={"type": "json_object"})
            content = response.choices[0].message.content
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
