"""Tools for turning a source-grounded outline into playable short-drama scenes."""

import hashlib
import re
from dataclasses import dataclass

from .book import Problem
from .models import is_audience
from .models import (
    CheckEpisodeBridge, EstimateSceneTime, PlanSeason, ReviewDialogue,
    Scene, Season, Settings, StageScene,
)


@dataclass
class EditorialContext:
    """Host-owned data for one run. The model supplies tool arguments separately."""
    settings: Settings
    passages: dict
    draft: Season | None
    locked: dict
    staging: dict

    @classmethod
    def for_run(cls, project, run, base):
        active = run["candidate"] or base
        locks = set(run["locked_scenes"])
        originals = {s["id"]: s for e in (base or {}).get("episodes", []) for s in e["scenes"]
                     if s["id"] in locks}
        return cls(Settings(**project["settings"]), {p["id"]: p for p in project["book"]["passages"]},
                   Season.model_validate(active) if active else None, originals, run.get("staging", {}))

    def check_refs(self, refs):
        missing = sorted(set(refs) - self.passages.keys())
        if missing:
            raise Problem(f"Missing passages: {missing}. Use source[].id in passages and sources, "
                          f"for example {', '.join(list(self.passages)[:3])}.")

    def check_lock(self, scene):
        if scene.id in self.locked and self.locked[scene.id] != scene.model_dump():
            raise Problem(f"{scene.id} is locked.")

    def scene(self, scene_id):
        if self.draft:
            for episode in self.draft.episodes:
                for scene in episode.scenes:
                    if scene.id == scene_id:
                        return scene
        raise Problem(f"Scene {scene_id} does not exist in this draft.")


def source_context(ctx, refs):
    ctx.check_refs(refs)
    selected = set(refs)
    ordered = list(ctx.passages.values())
    positions = set()
    for i, passage in enumerate(ordered):
        if passage["id"] in selected:
            positions.update(range(max(0, i - 1), min(len(ordered), i + 2)))
    return [ordered[i] for i in sorted(positions)]


def plan_season(ctx, episodes):
    if [e.number for e in episodes] != list(range(1, ctx.settings.episodes + 1)):
        raise Problem("The plan must cover each requested episode in order.")
    result = []
    for ep in episodes:
        scene_id = None
        if ep.choice_scene is not None:
            match = re.fullmatch(r"(?:E([0-9]{1,2})-S|S)?([0-9]+)", str(ep.choice_scene), re.I)
            if (not match or int(match[2]) < 1 or (int(match[2]) > 12 and not ctx.settings.automatic_runtime)
                    or (match[1] is not None and int(match[1]) != ep.number)):
                raise Problem(f"Episode {ep.number}: choice_scene={ep.choice_scene!r} is invalid. "
                              f"Use a scene number from 1 to 12 within episode {ep.number} "
                              f"(for example, 2 means E{ep.number:02d}-S02).")
            scene_id = f"E{ep.number:02d}-S{int(match[2]):02d}"
        if (ep.choice_scene is None) != (ep.choice_beat is None):
            raise Problem(f"Episode {ep.number}: supply both choice_scene and choice_beat (1–40) together.")
        ctx.check_refs(ep.sources)
        result.append({**ep.model_dump(), "choice_scene": scene_id, "budget_seconds": None if ctx.settings.automatic_runtime else ctx.settings.seconds,
                       "evidence": [{"id": ref, "page": ctx.passages[ref]["page"]} for ref in ep.sources]})
    return result


def speech_units(text):
    return len(re.findall(r"[\u3400-\u9fff]", text)), len(re.findall(r"[A-Za-z0-9]+", text))


def speech_floor(text):
    han, words = speech_units(text)
    return han / 5.5 + words / 3


def delivery(text):
    han, words = speech_units(text)
    pauses = re.findall(r"…+|\.{2,}|[。！？!?\.]+|[，、,；;：:]+", text)
    holds = sum(0.50 if p.startswith("…") or p.startswith("..") else
                0.16 if p[0] in "，、,；;：:" else 0.28 for p in pauses)
    return han / 4.0 + words / 2.5, holds


def estimate_scene_time(scene: Scene):
    lines = []
    previous_speaker = None
    voice = holds = changes = 0.0
    for i, beat in enumerate(scene.beats, 1):
        if not beat.speaker:
            continue
        duration, pause = delivery(beat.text)
        voice += duration
        holds += pause
        if previous_speaker and previous_speaker != beat.speaker:
            changes += 0.25
        previous_speaker = beat.speaker
        lines.append({"beat": i, "speaker": beat.speaker, "estimated_seconds": round(duration + pause, 2)})
    action_time = 1.2 * sum(b.kind == "action" for b in scene.beats)
    total = voice + holds + changes + action_time
    return {"scene": scene.id, "budget_seconds": scene.seconds, "speech_seconds": round(voice, 2),
            "pause_seconds": round(holds, 2), "speaker_change_seconds": round(changes, 2),
            "action_allowance_seconds": round(action_time, 2), "estimated_seconds": round(total, 2),
            "remaining_seconds": round(scene.seconds - total, 2), "over_budget": total > scene.seconds,
            "lines": lines}


def cue(scene, index):
    return {"beat": index + 1, **scene.beats[index].model_dump()}


def stage_scene(scene, directions=()):
    """Group written cues around each explicit visible action; leave missing visuals open."""
    shots = []
    for i, beat in enumerate(scene.beats):
        if beat.kind == "action" or not shots:
            shots.append({"shot": len(shots) + 1, "visual": None, "audio": []})
        if beat.kind == "action":
            shots[-1]["visual"] = cue(scene, i)
        else:
            shots[-1]["audio"].append(cue(scene, i))
    for direction in directions:
        number = direction["shot"]
        if not 1 <= number <= len(shots):
            raise Problem(f"Shot {number} does not exist in {scene.id}.")
        shot = shots[number - 1]
        if "direction" in shot:
            raise Problem(f"Duplicate direction for shot {number}.")
        shot["direction"] = {k: v for k, v in direction.items() if k != "shot"}
    return {"scene": scene.id, "setting": scene.setting, "sources": scene.sources,
            "takeaway": scene.takeaway, "shots": shots}


def staging_signature(scene):
    # A citation edit can preserve a shot. Changing the action, line, setting or budget expires it.
    data = scene.model_dump_json(include={"setting", "seconds", "beats"})
    return hashlib.sha256(data.encode()).hexdigest()


def current_staging(scene, records):
    saved = records.get(scene.id)
    return saved if saved and saved["signature"] == staging_signature(scene) else {}


def approved_staging(season, records):
    return {scene.id: saved for ep in season.episodes for scene in ep.scenes
            if (saved := current_staging(scene, records))}


def review_dialogue(scene):
    seen = {}
    lines = []
    for i, beat in enumerate(scene.beats):
        if not beat.speaker:
            continue
        flags = []
        normalized = re.sub(r"[\W_]", "", beat.text.casefold())
        key = (beat.speaker, normalized)
        repeated = seen.get(key) if normalized else None
        if repeated is not None:
            flags.append("Same speaker repeats the same line")
        if normalized:
            seen.setdefault(key, i + 1)
        voice, _ = delivery(beat.text)
        if voice > 8:
            flags.append("Long line: consider what the listener could see instead")
        lines.append({**cue(scene, i), "before": cue(scene, i - 1) if i else None,
                      "after": cue(scene, i + 1) if i + 1 < len(scene.beats) else None,
                      "purpose_check": "Why say this to this listener now? What changes if the line is cut?",
                      "flags": flags, "repeat_of_beat": repeated})
    return {"scene": scene.id, "sources": scene.sources, "lines": lines}


def episode_bridges(season):
    audience = {k.fact for k in season.opening_knowledge if is_audience(k.who)}
    for left, right in zip(season.episodes, season.episodes[1:]):
        audience.update(k.fact for s in left.scenes for k in s.learns if is_audience(k.who))
        exit_scene, entry_scene = left.scenes[-1], right.scenes[0]
        yield {"after_episode": left.number, "next_episode": right.number, "ending": left.ending,
               "exit": {"scene": exit_scene.id, "sources": exit_scene.sources,
                        "beats": [cue(exit_scene, i) for i in range(max(0, len(exit_scene.beats) - 3),
                                                                    len(exit_scene.beats))]},
               "entry": {"scene": entry_scene.id, "sources": entry_scene.sources,
                         "beats": [cue(entry_scene, i) for i in range(min(3, len(entry_scene.beats)))],
                         "requires": [k.fact for k in entry_scene.requires if is_audience(k.who)]},
               "audience_knows_at_cut": sorted(audience)}


def prepare_review(season, staging=None):
    """Use the same tools that are available interactively, for every submitted draft."""
    scene_reports = []
    for episode in season.episodes:
        for scene in episode.scenes:
            timing = estimate_scene_time(scene)
            timing.pop("lines")
            notes = [{"beat": row["beat"], "flags": row["flags"], "repeat_of_beat": row["repeat_of_beat"]}
                     for row in review_dialogue(scene)["lines"] if row["flags"]]
            shots = stage_scene(scene)["shots"]
            row = {"scene": scene.id, "timing": timing, "dialogue_notes": notes,
                   "visual_beats": [s["visual"]["beat"] for s in shots if s["visual"]],
                   "opens_without_visual": shots[0]["visual"] is None,
                   "dialogue_in_context": review_dialogue(scene)["lines"],
                   "continuity_beats": [cue(scene, i) for i, b in enumerate(scene.beats) if b.kind == "action"]}
            if saved := current_staging(scene, staging or {}):
                row["directions"] = saved["directions"]
            scene_reports.append(row)
    return {"scenes": scene_reports, "bridges": list(episode_bridges(season))}


def rewrite_scenes(ctx, replacements):
    if not ctx.draft:
        raise Problem("A local repair needs a draft or approved version.")
    patch = {}
    for scene in replacements:
        if scene.id in patch:
            raise Problem(f"Duplicate replacement for {scene.id}.")
        ctx.scene(scene.id)
        ctx.check_lock(scene)
        patch[scene.id] = scene
    episodes = [ep.model_copy(update={"scenes": [patch.get(s.id, s) for s in ep.scenes]})
                for ep in ctx.draft.episodes]
    return ctx.draft.model_copy(update={"episodes": episodes})


def patch_scenes(ctx, edits):
    replacements = []
    for edit in edits:
        original = ctx.scene(edit.scene)
        beats = list(original.beats)
        for change in edit.beats:
            if change.beat > len(beats):
                raise Problem(f"{edit.scene} has {len(beats)} beats. Use a one-based beat number.")
            beats[change.beat - 1] = change.replacement
        replacements.append(original.model_copy(update={"beats": beats, "seconds": edit.seconds or original.seconds}))
    return rewrite_scenes(ctx, replacements)


def run_editorial_tool(ctx, action):
    if isinstance(action, PlanSeason):
        return {"episodes": plan_season(ctx, action.episodes)}
    if isinstance(action, StageScene):
        scene = action.scene
        match = re.fullmatch(r"E(\d{2})-S(\d{2,})", scene.id)
        if not match or not 1 <= int(match[1]) <= ctx.settings.episodes or int(match[2]) < 1 or (int(match[2]) > 12 and not ctx.settings.automatic_runtime):
            raise Problem("Scene ID is outside this project's range.")
        ctx.check_lock(scene)
        ctx.check_refs(scene.sources)
        saved = current_staging(scene, ctx.staging).get("directions", [])
        directions = saved if action.directions is None else [d.model_dump() for d in action.directions]
        if scene.id in ctx.locked and directions != saved:
            raise Problem(f"Shot directions are locked for {scene.id}.")
        return {**stage_scene(scene, directions), "timing": estimate_scene_time(scene)}
    if isinstance(action, ReviewDialogue):
        return review_dialogue(ctx.scene(action.scene_id))
    if isinstance(action, EstimateSceneTime):
        return estimate_scene_time(ctx.scene(action.scene_id))
    if isinstance(action, CheckEpisodeBridge) and ctx.draft:
        for bridge in episode_bridges(ctx.draft):
            if bridge["after_episode"] == action.after_episode:
                return bridge
        raise Problem("No following episode exists for this bridge.")
    raise Problem("This tool requires a readable draft.")
