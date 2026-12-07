from .editorial import speech_floor
from .models import Season, Settings, is_audience
from .performance import unplayed_direction


def scenes_by_id(season):
    return {s["id"]: s for e in season["episodes"] for s in e["scenes"]} if season else {}


def inspect(season: Season, settings: Settings, passages, base=None, locks=()):
    """Check declared state in narrative order. Semantic review is a separate step."""
    errors = []
    state = {}
    facts = {f.id for f in season.facts}
    readers = {*season.characters, "Audience"}
    known = set()
    if len(facts) != len(season.facts) or len(readers) != len(season.characters) + 1:
        errors.append("Fact IDs and character names must be unique. Audience is reserved.")
    if [e.number for e in season.episodes] != list(range(1, settings.episodes + 1)):
        errors.append("Episode count or order differs from the settings.")

    def sources_exist(where, sources):
        bad = sorted(set(sources) - passages)
        if bad:
            errors.append(f"{where} references missing passages {bad}.")

    def pair(item, where):
        who = "Audience" if is_audience(item.who) else item.who
        if who not in readers or item.fact not in facts:
            errors.append(f"{where} references an undeclared character or fact: {item.who}/{item.fact}.")
        return who, item.fact

    for fact in season.facts:
        sources_exist(fact.id, fact.sources)
    for index, item in enumerate(season.opening_knowledge):
        entry = pair(item, "opening")
        if is_audience(item.who):
            errors.append(f"Remove Audience fact '{item.fact}' from opening_knowledge[{index}]. "
                          "Use propose to put it in learns on the scene where viewers first see or hear it.")
        else:
            known.add(entry)

    for ep in season.episodes:
        if not settings.automatic_runtime and len(ep.scenes) > 12:
            errors.append(f"Episode {ep.number} supports up to 12 scenes in timed series mode.")
        if not settings.automatic_runtime and sum(s.seconds for s in ep.scenes) != settings.seconds:
            errors.append(f"Episode {ep.number} must allocate {settings.seconds} seconds.")
        for index, scene in enumerate(ep.scenes, 1):
            expected = f"E{ep.number:02d}-S{index:02d}"
            if scene.id != expected:
                errors.append(f"Scene {scene.id} should be {expected}.")
            sources_exist(scene.id, scene.sources)
            for item in scene.requires:
                if pair(item, scene.id) not in known:
                    errors.append(f"{scene.id} assumes knowledge not yet established: {item.who}/{item.fact}.")
            spoken = []
            for index_in_scene, beat in enumerate(scene.beats, 1):
                if beat.kind == "action" and scene.id not in locks and (clause := unplayed_direction(beat.text)):
                    errors.append(f"{scene.id} beat {index_in_scene}: show a visible response to the trigger in place of '{clause}'.")
                if beat.speaker:
                    if beat.speaker not in season.characters:
                        errors.append(f"Speaker {beat.speaker} in {scene.id} is undeclared.")
                    spoken.append(beat.text)
            # Keep the established fast-speech floor distinct from the rehearsal estimate.
            speech_seconds = speech_floor(" ".join(spoken))
            if speech_seconds > scene.seconds + 1:
                errors.append(f"Speech exceeds the time budget for {scene.id}. The lines need about "
                              f"{speech_seconds:.1f}s and the scene has {scene.seconds}s. "
                              "Adjust the scene duration or shorten the lines.")
            known.update(pair(item, scene.id) for item in scene.learns)
        state[str(ep.number)] = {who: sorted(fact for person, fact in known if person == who)
                                 for who in sorted(readers)}

    current = scenes_by_id(season.model_dump())
    previous = scenes_by_id(base)
    old_facts = {f["id"]: f for f in base["facts"]} if base else {}
    new_facts = {f.id: f.model_dump() for f in season.facts}
    for sid in locks:
        if sid not in current or current[sid] != previous.get(sid):
            errors.append(f"{sid} is locked and was changed or removed.")
        elif any(old_facts.get(k["fact"]) != new_facts.get(k["fact"])
                 for k in previous[sid]["requires"] + previous[sid]["learns"]):
            errors.append(f"{sid} is locked and a linked fact changed.")
    return errors, state
