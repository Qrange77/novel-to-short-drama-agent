"""Extract Google's diagnostics without recording the SDK's request or debug dump."""
import json
import re

import httpx

from .book import Problem


def _text(value, limit):
    if not isinstance(value, str):
        return ""
    value = re.split(r"(?im)^\s*(?:request (?:body|headers)|messages|debug info)\s*:", value, maxsplit=1)[0]
    value = re.sub(r"(?i)\bBearer\s+[^\s,;]+|\bAIza[\w-]{25,}|\bya29\.[\w.-]+", "[redacted]", value)
    value = re.sub(r'(?i)(\b(?:api[_-]?key|access_token|refresh_token|client_secret|x-goog-api-key)\b["\']?\s*[:=]\s*)["\']?[^\s,"\'&}]+',
                   r"\1[redacted]", value)
    return " ".join(value.split())[:limit]


def _google_error(exc):
    # LiteLLM may manufacture an empty HTTP response while wrapping the original
    # VertexAIError. Its message then contains the Google JSON response body.
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        response = getattr(exc, "response", None)
        body = None
        if isinstance(response, httpx.Response):
            try:
                body = response.json()
            except (ValueError, httpx.ResponseNotRead):
                pass
        for value in (body, getattr(exc, "body", None), getattr(exc, "message", None)):
            if isinstance(value, str):
                start = re.search(r'\{\s*"error"\s*:', value)
                if not start:
                    continue
                try:
                    value, _ = json.JSONDecoder().raw_decode(value[start.start():])
                except ValueError:
                    continue
            if isinstance(value, dict):
                error = value.get("error", value)
                if isinstance(error, dict) and ("status" in error or "details" in error or "code" in error):
                    return error
        exc = exc.__cause__ or exc.__context__
    return {}


class VertexBadRequest(Problem):
    def __init__(self, exc, model, role, response_format):
        error = _google_error(exc)
        diagnostic = {"http_status": 400, "model": model, "role": role,
                      "response_format": response_format["type"]}
        if "json_schema" in response_format:
            diagnostic["schema"] = response_format["json_schema"]["name"]
        status = _text(error.get("status"), 80)
        if status:
            diagnostic["status"] = status
        message = _text(error.get("message"), 1600)
        if not message and not error:
            # Use a plain SDK message only, never an unparsed JSON/debug dump.
            plain = getattr(exc, "message", "").split("{", 1)[0]
            message = _text(plain.removeprefix("litellm.BadRequestError: "), 480)
        violations = []
        for item in error.get("details") or []:
            if not isinstance(item, dict):
                continue
            if item.get("reason"):
                diagnostic["reason"] = _text(item["reason"], 160)
            for row in item.get("fieldViolations") or []:
                if isinstance(row, dict):
                    violations.append({"field": _text(row.get("field"), 512),
                                       "description": _text(row.get("description"), 640)})
        if message:
            diagnostic["message"] = message
        if violations:
            diagnostic["field_violations"] = violations[:20]
        self.diagnostic = diagnostic
        label = diagnostic.get("schema", response_format["type"])
        explanation = message or diagnostic.get("reason") or "No provider message supplied."
        if violations:
            first = violations[0]
            explanation = f"{first['field']}: {first['description']}. {explanation}"
        code = f"400 {status}" if status else "400"
        super().__init__(f"Vertex AI rejected the {label} request ({code}). {explanation}", 502)
