"""Verify editorial evidence against the draft that is actually being published."""
import re
from decimal import Decimal
from .book import Problem
from .review_repair import MissingReviewEvidence


def runtime_only_direction(instruction):
    request = instruction.strip().casefold().rstrip(".!。！").strip()
    match = re.fullmatch(
        r"(?:please\s+)?(?:make (?:it|the film|the screenplay|the script) )?"
        r"(?:a (?:bit|little(?: bit)?) )?(shorter|longer)", request)
    if match:
        return match[1]
    if request in ("短一点", "再短一点", "把剧本缩短一点", "长一点", "再长一点", "把剧本加长一点"):
        return "shorter" if "短" in request else "longer"
    return None


def runtime_revision(instruction, base, candidate, automatic_runtime):
    """Measure an explicit whole-film length edit against the published parent."""
    direction = runtime_only_direction(instruction)
    if not base or not automatic_runtime or not direction:
        return None

    def seconds(season):
        return sum(s["seconds"] for ep in season["episodes"] for s in ep["scenes"])

    before = seconds(base)
    after = seconds(candidate) if candidate else None
    return {"direction": direction, "base_seconds": before, "candidate_seconds": after,
            "passed": None if after is None else (after < before if direction == "shorter" else after > before)}


def check_citation(ref, scenes):
    beats = scenes.get(ref.scene, {}).get("beats", [])
    if ref.beat > len(beats) or ref.quote.strip() != beats[ref.beat - 1]["text"]:
        raise Problem(f"Evidence does not match {ref.scene} beat {ref.beat}.")


def trace_prop(action, scenes):
    previous = None
    conflicts = []
    for event in action.events:
        check_citation(event.at, scenes)
        if previous:
            if (event.at.scene, event.at.beat) <= (previous.at.scene, previous.at.beat):
                raise Problem("Prop events must follow distinct beats in script order.")
            if event.requires is not None and previous.leaves.casefold() != event.requires.casefold():
                conflicts.append({"scene": event.at.scene, "category": "continuity",
                                  "sources": scenes[event.at.scene]["sources"],
                                  "evidence": [previous.at.model_dump(), event.at.model_dump()],
                                  "problem": f"{action.prop}: previously {previous.leaves}; this beat requires {event.requires}.",
                                  "repair": "Change the conflicting beat or show the missing transition."})
        previous = event
    return {"prop": action.prop, "events": [e.model_dump() for e in action.events], "conflicts": conflicts}


def verify_review(review, scenes, require_audit):
    for line in review.line_readings:
        check_citation(line.at, scenes)
        if not scenes[line.at.scene]["beats"][line.at.beat - 1]["speaker"]:
            raise Problem("A dialogue reading requires a spoken beat.")
        if line.decision != "keep" and not any(f.scene == line.at.scene for f in review.findings):
            raise Problem("Send the writer a repair for the line marked for cutting or rewriting.")
    for item in [*review.audits, *review.findings]:
        for ref in item.evidence:
            check_citation(ref, scenes)
    missing = []
    for number, issue in enumerate(review.findings, 1):
        if issue.scene not in scenes:
            raise Problem(f"Finding {number} refers to unknown scene {issue.scene}. Use a current candidate scene.")
        if issue.category == "source" and not issue.sources:
            raise Problem("A source finding needs at least one original passage.")
        if issue.category != "source" and not any(ref.scene == issue.scene for ref in issue.evidence):
            missing.append({"number": number, "category": issue.category, "scene": issue.scene,
                            "problem": issue.problem, "repair": issue.repair,
                            "scene_beat_count": len(scenes[issue.scene]["beats"])})
        elif issue.category == "continuity" and len({(r.scene, r.beat) for r in issue.evidence}) < 2:
            raise Problem("A continuity finding needs the earlier state and the conflicting beat.")
    if missing:
        raise MissingReviewEvidence("Each flagged finding needs its own evidence from its exact scene.",
                                    review, "findings", missing)
    if require_audit and review.decision == "accept":
        if any(b["speaker"] for s in scenes.values() for b in s["beats"]) and not review.line_readings:
            raise Problem("Assess a spoken line: cite its listener, intention and the effect of cutting it.")
        missing = {"continuity", "request", "dialogue", "pacing"} - {a.category for a in review.audits}
        if missing:
            raise Problem(f"Supply evidence and a judgment for: {', '.join(sorted(missing))}.")


_SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_NUMBERS = {word: i for i, word in enumerate(_SMALL)}
for i, word in enumerate(_TENS, 2):
    _NUMBERS[word] = i * 10
    for j in range(1, 10):
        _NUMBERS[f"{word} {_SMALL[j]}"] = i * 10 + j
_NUMBER = r"(?:\d+(?:\.\d+)?|" + "|".join(sorted(_NUMBERS, key=len, reverse=True)) + ")"
_BILLS = re.compile(rf"\b(?P<count>{_NUMBER})\s+(?:\$(?P<symbol>\d+(?:\.\d+)?)|(?P<face>{_NUMBER}) dollars?) (?:bills|notes|banknotes)\b")
_DOLLARS = re.compile(rf"\$(?P<symbol>\d+(?:\.\d+)?)|\b(?P<face>{_NUMBER}) dollars?\b")


def amount(value):
    return Decimal(_NUMBERS[value]) if value in _NUMBERS else Decimal(value)


def usd_token(value):
    return " usd_" + format(value.normalize(), "f").replace(".", "_") + " "


def words(text):
    text = re.sub(r"[-‐‑–]", " ", text.casefold())
    text = _BILLS.sub(lambda m: usd_token(amount(m["count"]) * amount(m["face"] or m["symbol"])), text)
    text = _DOLLARS.sub(lambda m: usd_token(amount(m["face"] or m["symbol"])), text)
    return re.findall(r"[\w]+", text)


def matches(text, form):
    """Compare complete phrases after normalizing punctuation and common US cash expressions."""
    needle, actual = words(form), words(text)
    return bool(needle) and any(actual[i:i + len(needle)] == needle for i in range(len(actual) - len(needle) + 1))


def reveal_checks(season, rules):
    results = []
    for rule in rules:
        first = None
        for ep in season.episodes:
            for scene in ep.scenes:
                for i, beat in enumerate(scene.beats, 1):
                    if any(matches(beat.text, form) for form in rule["forms"]):
                        first = {"episode": ep.number, "scene": scene.id, "beat": i, "quote": beat.text}
                        break
                if first:
                    break
            if first:
                break
        results.append({"name": rule["name"], "expected_episode": rule["episode"], "first": first,
                        "passed": first is not None and first["episode"] == rule["episode"]})
    return results


def pacing_report(season, plan):
    targets = {row["number"]: row for row in (plan or {}).get("episodes", [])}
    rows = []
    for episode in season.episodes:
        target = targets.get(episode.number, {})
        elapsed = 0
        windows = []
        located = None
        for scene in episode.scenes:
            windows.append({"scene": scene.id, "start_budget": elapsed, "end_budget": elapsed + scene.seconds})
            index = target.get("choice_beat")
            if target.get("choice_scene") == scene.id and index and index <= len(scene.beats):
                located = {"scene": scene.id, "beat": index, "quote": scene.beats[index-1].text}
            elapsed += scene.seconds
        missing = bool(target.get("choice_scene")) and located is None
        row = {"episode": episode.number, "choice": target.get("choice"), "located_choice": located,
               "missing_planned_beat": missing, "scene_windows": windows, "budget_seconds": elapsed}
        if missing:
            row["invalid_location"] = {"scene": target["choice_scene"], "beat": target.get("choice_beat")}
            row["available_beats"] = [
                {"scene": scene.id, "beats": [{"beat": i, "text": beat.text} for i, beat in enumerate(scene.beats, 1)]}
                for scene in episode.scenes]
        rows.append(row)
    return rows
