"""Run a complete adaptation using a server-configured chat model."""
import json
import re

from pydantic import ValidationError

from .book import Problem
from .checks import scenes_by_id
from .studio_trace import operation
from .model_calls import ChatModel, OutputLimit
from .review_repair import MissingReviewEvidence
from .models import ACTION, PlanSeason, Propose, ReadSource, Review, RewriteScenes, RunRequest, StageScene, Step, is_audience


def resolve_model_references(reply, packet):
    """Convert a verbatim, unambiguous citation to the identifier used by the store."""
    passages = {p["id"]: p["text"] for p in packet["source"]}

    def resolve(value, entries, *, allow_excerpt=False):
        if value in entries:
            return value
        matches = [key for key, text in entries.items() if text == value]
        if not matches and allow_excerpt and len(value) >= 12:
            matches = [key for key, text in entries.items() if value in text]
        return matches[0] if len(matches) == 1 else value

    refs = []
    scenes = []
    facts = {}
    knowledge = []
    if isinstance(reply, ReadSource):
        refs.append(reply.passages)
    elif isinstance(reply, PlanSeason):
        refs.extend(ep.sources for ep in reply.episodes)
    elif isinstance(reply, Propose):
        facts = {f.id: f.meaning for f in reply.season.facts}
        refs.extend(f.sources for f in reply.season.facts)
        knowledge.extend(reply.season.opening_knowledge)
        scenes = [s for ep in reply.season.episodes for s in ep.scenes]
    elif isinstance(reply, (StageScene, RewriteScenes)):
        draft = packet.get("candidate") or packet.get("base_script") or {}
        facts = {f["id"]: f["meaning"] for f in draft.get("facts", [])}
        scenes = [reply.scene] if isinstance(reply, StageScene) else reply.scenes
    elif isinstance(reply, Review):
        refs.extend(f.sources for f in reply.findings)
        draft_scenes = scenes_by_id(packet.get("candidate"))
        citations = [ref for item in (*reply.audits, *reply.findings, *reply.story_turns) for ref in item.evidence]
        citations.extend(line.at for line in reply.line_readings)
        for ref in citations:
            beats = draft_scenes.get(ref.scene, {}).get("beats", [])
            if ref.beat <= len(beats) and beats[ref.beat - 1]["text"] == ref.quote:
                continue
            positions = [i for i, beat in enumerate(beats, 1) if beat["text"] == ref.quote]
            if len(positions) == 1:
                ref.beat = positions[0]
    for scene in scenes:
        refs.append(scene.sources)
        knowledge.extend([*scene.requires, *scene.learns])
    for group in refs:
        group[:] = [resolve(v, passages, allow_excerpt=True) for v in group]
    for item in knowledge:
        item.fact = resolve(item.fact, facts)
    if isinstance(reply, Propose):
        # A recorded on-screen reveal already supplies the correct location. Never guess one.
        revealed = {item.fact for scene in scenes for item in scene.learns if is_audience(item.who)}
        reply.season.opening_knowledge = [
            item for item in reply.season.opening_knowledge
            if not (is_audience(item.who) and item.fact in revealed)
        ]


def rejection_detail(exc):
    if isinstance(exc, Problem):
        return str(exc)[:450]
    issues = []
    for err in exc.errors(include_url=False, include_input=False)[:3]:
        field = ".".join(map(str, err["loc"])) or "response"
        if err["type"] in {"union_tag_invalid", "union_tag_not_found"}:
            issues.append("action: supply an allowed action name at the top level")
        else:
            issues.append(f"{field}: {err['msg']}")
    return " / ".join(issues)[:450]


class ActionFormatError(Problem):
    """A model reply that needs fresh JSON if local validation cannot recover it."""

    def __init__(self, message, action=None):
        super().__init__(message)
        self.action = action


def parse_action(content, pending_review=None, candidate=None, *, ignore_unrequested_reveals=False):
    fenced = re.fullmatch(r"\s*```(?:json)?\s*\n(.*?)\n\s*```\s*", content, re.DOTALL | re.IGNORECASE)
    raw = fenced.group(1) if fenced else content
    repairs = set()

    def read_fields(pairs):
        fields = {}
        for key, value in pairs:
            name = key.strip()
            if name in fields:
                raise ActionFormatError(f"Duplicate JSON field {name!r}. Supply it exactly once.")
            if name != key:
                repairs.add("Trimmed whitespace from field names.")
            fields[name] = value
        return fields

    try:
        try:
            data = json.loads(raw, object_pairs_hook=read_fields)
        except json.JSONDecodeError as exc:
            # Insert a separator only before a recognizable object field.
            # Splitting adjacent string values could alter dialogue or evidence.
            if exc.msg != "Expecting ',' delimiter" or not re.match(r'"[^"\\]*"\s*:', raw[exc.pos:]):
                raise
            data = json.loads(raw[:exc.pos] + "," + raw[exc.pos:], object_pairs_hook=read_fields)
            repairs.add("Inserted a missing comma between fields.")
    except json.JSONDecodeError as exc:
        # A leading action field can select the retry schema even when the draft itself is unreadable.
        header = re.match(r'\s*\{\s*"action"\s*:\s*"([a-z_]+)"\s*[,}]', raw)
        raise ActionFormatError(f"Invalid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}.",
                                header.group(1) if header else None) from exc
    except RecursionError as exc:
        raise ActionFormatError("JSON exceeds the supported nesting depth.") from exc
    action = data.get("action") if isinstance(data, dict) else None
    if ignore_unrequested_reveals and action in ("propose", "rewrite_scenes"):
        # submit_draft already discards model-invented timing rules on these runs.
        for obj in (data, data.get("season") if action == "propose" else None):
            if isinstance(obj, dict) and "reveals" in obj:
                obj.pop("reveals")
                repairs.add("Omitted unrequested reveal timing rules.")
    if action == "propose" and isinstance(data.get("season"), dict) and "reveals" in data["season"]:
        if "reveals" in data:
            raise ActionFormatError("Supply reveals exactly once at the top level, beside season.", action)
        data["reveals"] = data["season"].pop("reveals")
        repairs.add("Moved season.reveals to the top-level reveals field.")
    try:
        if pending_review is not None and isinstance(data, dict) and data.get("action") == "repair_review":
            reply = pending_review.apply(data, candidate)
        else:
            reply = ACTION.validate_python(data)
    except ValidationError as exc:
        raise ActionFormatError(rejection_detail(exc), action) from exc
    return reply, " ".join(sorted(repairs))


def drive(harness, run_id, model):
    from .runtime import estimate_runtime
    estimate_runtime(harness, run_id, model)
    while True:
        packet = harness.packet(run_id)
        previous_issue = None
        pending_review = None
        for attempt in range(3):
            role = "Writer" if packet["role"] == "writing" else "Critic"
            content = ""
            try:
                with operation(role, "model_call", {"turn": packet["turn"] + 1, "attempt": attempt + 1,
                                                   "settings": packet["settings"], "request": packet["user_request"],
                                                   "correction": packet.get("correction")}) as output:
                    content = model(packet)
                    output["reply_preview"] = content[:320]
                    reply, repaired = parse_action(content, pending_review, packet.get("candidate"),
                                                   ignore_unrequested_reveals=packet["role"] == "writing"
                                                   and (bool(packet.get("runtime_revision"))
                                                        or (not packet["user_request"].strip() and not packet["reveals"])))
                    if repaired:
                        output["format_repair"] = repaired
                    resolve_model_references(reply, packet)
                    allowed = {schema["properties"]["action"]["const"] for schema in packet["schemas"]}
                    if reply.action not in allowed:
                        raise Problem(f"Choose an action available to the current role: {', '.join(sorted(allowed))}.")
                    pending_review = None
                    packet.pop("review_repair", None)
                with operation(role, reply.action, reply.model_dump(exclude={"action"})) as output:
                    run = harness.step(run_id, Step(turn=packet["turn"], reply=reply), via="model_api")
                    output.update(run["trace"][-1])
                    if run.get("tool_result"):
                        output["tool_result"] = run["tool_result"]["result"]
                break
            except (ValidationError, Problem) as exc:
                if isinstance(exc, Problem) and exc.status != 422:
                    raise
                detail = rejection_detail(exc)
                if attempt == 2:
                    raise Problem(f"The model replied, but its {packet['role']} action failed validation "
                                  f"three times (turn {packet['turn'] + 1}). Last issue: {detail}", 502) from exc
                if isinstance(exc, MissingReviewEvidence):
                    pending_review = exc
                    packet["review_repair"] = {"field": exc.field, "targets": exc.targets}
                if pending_review is not None:
                    packet.pop("last_rejected_action", None)
                    correction = detail + " Patch the requested items against the current candidate. If the decision or finding is unsupported, submit a complete corrected review instead."
                    if isinstance(exc, OutputLimit):
                        packet["truncated_tokens"] = exc.tokens
                elif isinstance(exc, (OutputLimit, ActionFormatError)):
                    packet.pop("last_rejected_action", None)
                    if packet["role"] == "writing" and isinstance(exc, ActionFormatError):
                        action = exc.action
                        if not action and packet.get("season_plan") and not (packet.get("candidate") or packet.get("base_script")):
                            action = "propose"
                        packet["retry_action"] = action
                    if isinstance(exc, OutputLimit):
                        packet["truncated_tokens"] = exc.tokens
                    correction = detail + " Generate one fresh, complete JSON action using the allowed schema. Keep all story turns and use concise beat text."
                    if detail == previous_issue:
                        correction += " The same error recurred. Simplify optional fields and construct the object again from the saved story context."
                else:
                    packet.pop("retry_action", None)
                    packet["last_rejected_action"] = content[:12000]
                    correction = detail
                previous_issue = detail
                packet["correction"] = correction
        if run["status"] == "done":
            return run
        if run["status"] not in ("writing", "reviewing"):
            last = run["trace"][-1]
            if checks := last.get("checks"):
                raise Problem(f"Draft {run['attempts']} failed validation. " + " ".join(checks), 422)
            if last.get("reason"):
                raise Problem(last["reason"], 409)
            findings = [item["problem"] for item in last.get("findings", [])]
            raise Problem("The editorial run reached its limit before approval. " + " ".join(findings), 422)


def screenplay(season):
    lines = [season["title"]]
    for episode in season["episodes"]:
        if len(season["episodes"]) > 1:
            lines.extend(["", f"EPISODE {episode['number']} — {episode['title']}"])
        for scene in episode["scenes"]:
            lines.extend(["", scene["setting"], ""])
            for beat in scene["beats"]:
                if beat["speaker"]:
                    mode = {"inner_voice": " (V.O.)", "offscreen": " (O.S.)"}.get(beat["kind"], "")
                    lines.append(f"{beat['speaker'].upper()}{mode}: {beat['text']}")
                else:
                    prefix = "SOUND: " if beat["kind"] == "sfx" else ""
                    lines.append(prefix + beat["text"])
    return "\n".join(lines) + "\n"


def adapt_version(harness, book, settings, request=None, model=None, *, owner=None):
    model = model if model is not None else ChatModel()
    project = harness.store.add(book, settings, owner=owner)
    run = harness.start(project, request or RunRequest(base_version=0), "model_session")
    approved = drive(harness, run["id"], model)
    with harness.store.session(project=project) as db:
        version = harness.store.version(db, project, approved["version"])
    return project, approved["version"], version["season"]


def adapt(harness, book, settings, request=None, model=None):
    _, _, season = adapt_version(harness, book, settings, request, model)
    return screenplay(season)
