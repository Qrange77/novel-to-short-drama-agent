"""Allocate a scene's locked edit time and dialogue before requesting camera directions."""
import math
import re

from .book import Problem
from .editorial import delivery


SHORT_LINE_SECONDS = 3.2


def speech_parts(text):
    # A brief line can finish on its natural inflection before the next visual cut.
    if sum(delivery(text)) <= SHORT_LINE_SECONDS:
        yield text
        return
    words = text.split(" ")
    while sum(delivery(" ".join(words))) > SHORT_LINE_SECONDS:
        end = 1
        while end < len(words) and sum(delivery(" ".join(words[:end+1]))) <= 2.5:
            end += 1
        if end == 1 and sum(delivery(words[0])) > 15:
            raise Problem("A spoken fragment exceeds the clip limit without an editable word boundary.")
        # Prefer punctuation and leave enough words to perform the final fragment.
        balanced = min(end, max(1, len(words) - 2))
        breaks = [i for i in range(2, balanced+1) if re.search(r"[.!?,;:—][’'\"]?$", words[i-1])]
        cut = breaks[-1] if breaks else balanced
        yield " ".join(words[:cut])
        words = words[cut:]
    if words:
        yield " ".join(words)


def beat_durations(scene):
    entries = []
    for number, beat in enumerate(scene["beats"], 1):
        parts = list(speech_parts(beat["text"])) if beat["speaker"] else [None]
        for part in parts:
            minimum = max(500, math.ceil(sum(delivery(part)) * 1000)) if part else 500
            entries.append((number, beat["kind"], part, minimum))
    return entries


def edit_budgets(scenes):
    budgets = [s["seconds"] for s in scenes]
    minimums = [math.ceil(sum(entry[3] for entry in beat_durations(s)) / 1000) for s in scenes]
    for i, minimum in enumerate(minimums):
        need = minimum - budgets[i]
        if need <= 0:
            continue
        for j in [*range(i+1, len(scenes)), *range(i-1, -1, -1)]:
            transfer = min(need, max(0, budgets[j] - minimums[j]))
            budgets[i] += transfer
            budgets[j] -= transfer
            need -= transfer
            if not need:
                break
        if need:
            raise Problem(f"{scenes[i]['id']}: dialogue and action exceed the entire episode's edit budget.")
    return budgets


def edit_windows(scene):
    # Work in integer milliseconds so the final cut matches the scene's edit budget exactly.
    entries = beat_durations(scene)
    remaining = scene["seconds"] * 1000 - sum(e[3] for e in entries)
    if remaining < 0:
        raise Problem(f"{scene['id']}: approved dialogue needs more time than the scene allows.")
    # Silent physical business can expand. Never stretch a spoken syllable to fill a scene.
    physical = [i for i, e in enumerate(entries) if e[1] == "action"]
    recipients = physical or list(range(len(entries)))
    quotient, remainder = divmod(remaining, len(recipients))
    extra = {index: quotient + (rank < remainder) for rank, index in enumerate(recipients)}
    windows = []
    for i, (number, kind, part, minimum) in enumerate(entries):
        budget = minimum + extra.get(i, 0)
        active = budget if kind == "action" else minimum
        count = max(1, math.ceil(active / 2400)) if kind == "action" else 1
        cuts = [(active * (j + 1) // count - active * j // count, part, kind) for j in range(count)]
        tail = budget - active
        if tail and tail < 500:
            ms, line, cue = cuts[-1]
            cuts[-1] = (ms + tail, line, cue)
        elif tail:
            count = math.ceil(tail / 2400)
            cuts.extend((tail * (j + 1) // count - tail * j // count, None, "reaction") for j in range(count))
        for duration, line, cue in cuts:
            windows.append({"shot": len(windows) + 1, "beat": number, "seconds": duration / 1000,
                            "kind": cue, "speech": line})
    # A scripted contact sound travels with the action when both fit the same clip.
    joined = []
    for w in windows:
        prev = joined[-1] if joined else None
        if (w["kind"] == "sfx" and prev and prev["kind"] == "action" and
                prev["beat"] == w["beat"] - 1 and prev["seconds"] + w["seconds"] <= SHORT_LINE_SECONDS):
            prev["sound_beat"] = w["beat"]
            prev["sound_start"] = prev["seconds"]
            prev["seconds"] = round(prev["seconds"] + w["seconds"], 3)
        else:
            joined.append({**w, "shot": len(joined)+1})
    return joined
