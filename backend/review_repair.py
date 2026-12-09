"""Complete missing evidence in a model review of the current candidate."""
from typing import Literal

from pydantic import Field

from .book import Problem
from .checks import scenes_by_id
from .models import Citation, Model, Name, Review, StoryTurnReading, Text


class BeatLocation(Model):
    scene: Name
    beat: int = Field(strict=True, ge=1, le=40)


class ReviewItemPatch(Model):
    number: int = Field(strict=True, ge=1)
    evidence: list[BeatLocation] = Field(min_length=1, max_length=8)
    change: Text | None = None


class ReviewPatch(Model):
    action: Literal["repair_review"]
    items: list[ReviewItemPatch] = Field(min_length=1)


class MissingReviewEvidence(Problem):
    def __init__(self, message, review, field, targets):
        super().__init__(message)
        self.review = review
        self.field = field
        self.targets = targets

    def apply(self, data, candidate):
        patch = ReviewPatch.model_validate(data)
        expected = sorted(target["number"] for target in self.targets)
        if sorted(item.number for item in patch.items) != expected:
            raise Problem(f"Supply each requested {self.field} number exactly once: {expected}.")
        scenes = scenes_by_id(candidate)
        review = self.review.model_copy(deep=True)
        for item in patch.items:
            citations = []
            for loc in item.evidence:
                beats = scenes.get(loc.scene, {}).get("beats", [])
                if loc.beat > len(beats):
                    raise Problem(f"No such candidate beat: {loc.scene} beat {loc.beat}.")
                citations.append(Citation(**loc.model_dump(), quote=beats[loc.beat - 1]["text"]))
            if self.field == "findings":
                finding = review.findings[item.number - 1]
                if item.change is not None or not any(ref.scene == finding.scene for ref in citations):
                    raise Problem(f"Finding {item.number} needs evidence in {finding.scene}; supply only evidence.")
                finding.evidence.extend(ref for ref in citations if ref not in finding.evidence)
            else:
                if not item.change:
                    raise Problem(f"Explain the dramatized change in story section {item.number}.")
                review.story_turns.append(StoryTurnReading(section=item.number, change=item.change, evidence=citations))
        # Revalidate the merged structure, including the combined evidence limits.
        return Review.model_validate(review.model_dump())
