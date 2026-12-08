"""Estimate playable story time before drafting a continuous film."""
from math import ceil
from pydantic import Field

from .models import Model, Refs, Text
from .production import ask
from .store import encode
from .studio_trace import operation


class StorySection(Model):
    event: Text
    sources: Refs
    spoken_words: int = Field(ge=0)
    action_seconds: int = Field(ge=0)
    pause_seconds: int = Field(ge=0)
    timing_basis: Text


class RuntimePlan(Model):
    sections: list[StorySection] = Field(min_length=1)
    uncertainty: Text


def estimate_runtime(harness, run_id, model):
    with harness.store.session(run=run_id) as db:
        run = harness.store.run(db, run_id)
        project = harness.store.project(db, run["project"])
    if not project["settings"].get("automatic_runtime") or run.get("runtime_estimate"):
        return
    passages = project["book"]["passages"]
    known = {p["id"] for p in passages}

    def validate(plan):
        for section in plan.sections:
            if set(section.sources) - known:
                raise ValueError("Every section must cite existing source passage IDs.")
            if not (section.spoken_words or section.action_seconds or section.pause_seconds):
                raise ValueError("Allow playable time for every section.")

    with operation("Timing editor", "estimate_story_runtime", {"source": project["book"]["filename"],
                   "passages": len(passages), "words_per_minute": 150}) as output:
        plan = ask(model, "estimate_runtime",
                   "Read the whole source. Design one continuous English short film. Identify the dramatic "
                   "turns, choices, reactions and consequences that deserve screen time in source order. "
                   "Estimate likely spoken words after adaptation, physical action outside speech, and "
                   "additional purposeful silence. Avoid double counting overlapping action and dialogue. "
                   "Explain each estimate and its source. Do not aim for a preset duration or episode count.",
                   RuntimePlan, {"source": passages}, validate)
        sections = [dict(s.model_dump(), seconds=ceil(s.spoken_words / 2.5 + s.action_seconds + s.pause_seconds))
                    for s in plan.sections]
        estimate = {"seconds": sum(s["seconds"] for s in sections), "sections": sections,
                    "words_per_minute": 150, "uncertainty": plan.uncertainty}
        output.update(seconds=estimate["seconds"], sections=len(sections), uncertainty=plan.uncertainty)
        def save(db):
            state = harness.store.run(db, run_id)
            state["runtime_estimate"] = estimate
            db.execute("UPDATE runs SET state=? WHERE id=?", (encode(state), run_id))
        harness.store.update(save, run=run_id)
