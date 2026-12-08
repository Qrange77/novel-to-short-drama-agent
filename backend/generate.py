"""Run a complete adaptation using a server-configured chat model."""
import re

from pydantic import ValidationError

from .book import Problem
from .studio_trace import operation
from .model_calls import ChatModel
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


def drive(harness, run_id, model):
    from .runtime import estimate_runtime
    estimate_runtime(harness, run_id, model)
    while True:
        packet = harness.packet(run_id)
        for attempt in range(3):
            role = "Writer" if packet["role"] == "writing" else "Critic"
            with operation(role, "model_call", {"turn": packet["turn"] + 1, "attempt": attempt + 1,
                                               "settings": packet["settings"], "request": packet["user_request"],
                                               "correction": packet.get("correction")}) as output:
                content = model(packet)
                output["reply_preview"] = content[:320]
            try:
                fenced = re.fullmatch(r"\s*```(?:json)?\s*\n(.*?)\n\s*```\s*", content, re.DOTALL | re.IGNORECASE)
                reply = ACTION.validate_json(fenced.group(1) if fenced else content)
                resolve_model_references(reply, packet)
                allowed = {schema["properties"]["action"]["const"] for schema in packet["schemas"]}
                if reply.action not in allowed:
                    raise Problem(f"Choose an action available to the current role: {', '.join(sorted(allowed))}.")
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
                packet["last_rejected_action"] = content[:12000]
                packet["correction"] = detail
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


def adapt_version(harness, book, settings, request=None, model=None):
    model = model if model is not None else ChatModel()
    project = harness.store.add(book, settings)
    run = harness.start(project, request or RunRequest(base_version=0), "model_session")
    approved = drive(harness, run["id"], model)
    with harness.store.session(project=project) as db:
        version = harness.store.version(db, project, approved["version"])
    return project, approved["version"], version["season"]


def adapt(harness, book, settings, request=None, model=None):
    _, _, season = adapt_version(harness, book, settings, request, model)
    return screenplay(season)
