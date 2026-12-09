from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Text = Annotated[str, Field(min_length=1, max_length=2000)]
Name = Annotated[str, Field(min_length=1, max_length=80)]
Refs = Annotated[list[Name], Field(min_length=1, max_length=30)]


class Settings(Model):
    episodes: int = Field(default=3, ge=1, le=8)
    seconds: int = Field(default=60, ge=20, le=180)
    automatic_runtime: bool = False


class Fact(Model):
    id: Name
    meaning: Text
    sources: Refs


def is_audience(who):
    # Earlier persisted drafts used the localized name for this reserved role.
    return who in {"Audience", "\u89c2\u4f17"}


class Knowledge(Model):
    who: Name
    fact: Name


class Beat(Model):
    kind: Literal["action", "dialogue", "inner_voice", "offscreen", "sfx"]
    speaker: str = Field(max_length=80)
    text: Text

    @model_validator(mode="after")
    def check_speaker(self):
        spoken = self.kind in {"dialogue", "inner_voice", "offscreen"}
        if spoken != bool(self.speaker):
            raise ValueError("Spoken cues require a speaker. Action and sfx use an empty speaker.")
        return self


class Scene(Model):
    id: Name
    setting: Text
    seconds: int = Field(gt=0, le=180)
    sources: Refs
    requires: list[Knowledge]
    learns: list[Knowledge]
    beats: list[Beat] = Field(min_length=1, max_length=40)
    takeaway: Text


class Episode(Model):
    number: int
    title: Name
    conflict: Text
    ending: Text
    scenes: list[Scene] = Field(min_length=1)


class Season(Model):
    title: Name
    characters: list[Name] = Field(min_length=1, max_length=40)
    facts: list[Fact] = Field(min_length=1, max_length=150)
    opening_knowledge: list[Knowledge] = Field(description=(
        "Facts named characters know before the first scene. Use [] if none. "
        "Record Audience knowledge in learns on the scene that first shows or tells the viewer."
    ))
    episodes: list[Episode] = Field(min_length=1, max_length=8)


class ReadSource(Model):
    action: Literal["read_source"]
    passages: Refs


class RevealRule(Model):
    name: Name
    episode: int = Field(ge=1, le=8)
    forms: list[Name] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def check_forms(self):
        if not all(any(ch.isalnum() for ch in form) for form in self.forms):
            raise ValueError("A reveal form must contain a word or number.")
        return self


class Propose(Model):
    action: Literal["propose"]
    season: Season
    reveals: list[RevealRule] = Field(default_factory=list, max_length=20)


class EpisodePlan(Model):
    number: int = Field(ge=1, le=8)
    goal: Text
    choice: Text
    choice_scene: Annotated[int, Field(strict=True, ge=1)] | Name | None = Field(
        default=None, description="Scene number within this episode. "
        "For example, 2 means the second scene of this episode. A full scene ID is also accepted.")
    choice_beat: int | None = Field(default=None, ge=1, le=40)
    consequence: Text
    ending: Text
    sources: Refs


class PlanSeason(Model):
    action: Literal["plan_season"]
    episodes: list[EpisodePlan] = Field(min_length=1, max_length=8)


class ShotDirection(Model):
    shot: int = Field(ge=1, le=40)
    framing: Name
    focus: Text
    performance: Text


class StageScene(Model):
    action: Literal["stage_scene"]
    scene: Scene
    directions: Annotated[list[ShotDirection], Field(max_length=40)] | None


class RewriteScenes(Model):
    action: Literal["rewrite_scenes"]
    scenes: list[Scene] = Field(min_length=1, max_length=96)
    reveals: list[RevealRule] = Field(default_factory=list, max_length=20)


class BeatEdit(Model):
    beat: int = Field(ge=1, le=40)
    replacement: Beat


class SceneEdit(Model):
    scene: Name
    seconds: int | None = Field(default=None, gt=0, le=180)
    beats: list[BeatEdit] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def check_edits(self):
        if self.seconds is None and not self.beats:
            raise ValueError("Supply a duration or at least one beat replacement.")
        if len({edit.beat for edit in self.beats}) != len(self.beats):
            raise ValueError("Specify each beat only once.")
        return self


class PatchScenes(Model):
    action: Literal["patch_scenes"]
    scenes: list[SceneEdit] = Field(min_length=1, max_length=96)


class ChoiceLocation(Model):
    episode: int = Field(ge=1, le=8)
    scene: Name
    beat: int = Field(ge=1, le=40)


class RepairChoiceBeats(Model):
    action: Literal["repair_choice_beats"]
    choices: list[ChoiceLocation] = Field(default_factory=list, max_length=8)
    unshown_episodes: list[Annotated[int, Field(ge=1, le=8)]] = Field(default_factory=list, max_length=8)


class ReviewDialogue(Model):
    action: Literal["review_dialogue"]
    scene_id: Name


class EstimateSceneTime(Model):
    action: Literal["estimate_scene_time"]
    scene_id: Name


class CheckEpisodeBridge(Model):
    action: Literal["check_episode_bridge"]
    after_episode: int = Field(ge=1, le=7)


class Citation(Model):
    scene: Name
    beat: int = Field(ge=1, le=40)
    quote: Text


class PropEvent(Model):
    at: Citation
    requires: Name | None
    leaves: Name


class TraceProp(Model):
    action: Literal["trace_prop"]
    prop: Name
    events: list[PropEvent] = Field(min_length=2, max_length=50)


class Audit(Model):
    category: Literal["continuity", "request", "dialogue", "pacing"]
    assessment: Text
    evidence: list[Citation] = Field(min_length=1, max_length=8)


class LineReading(Model):
    at: Citation
    listener: Name
    intention: Text
    effect_if_cut: Text
    decision: Literal["keep", "rewrite", "cut"]


class Finding(Model):
    category: Literal["source", "continuity", "request", "dialogue", "pacing"] = "source"
    evidence: list[Citation] = Field(default_factory=list, max_length=8)
    scene: Name
    sources: list[Name] = Field(default_factory=list, max_length=30)
    problem: Text
    repair: Text


class StoryTurnReading(Model):
    section: int = Field(ge=1)
    change: Text
    evidence: list[Citation] = Field(min_length=1, max_length=5)


class Review(Model):
    story_turns: list[StoryTurnReading] = Field(default_factory=list)
    action: Literal["review"]
    decision: Literal["accept", "revise"]
    line_readings: list[LineReading] = Field(default_factory=list, max_length=40)
    audits: list[Audit] = Field(default_factory=list, max_length=32)
    findings: list[Finding] = Field(max_length=12)
    rationale: Text

    @model_validator(mode="after")
    def check_decision(self):
        if (self.decision == "revise") != bool(self.findings):
            raise ValueError("A revision needs at least one finding. An acceptance has none.")
        return self


Action = Annotated[
    ReadSource | Propose | Review | TraceProp | PlanSeason | StageScene | RewriteScenes
    | ReviewDialogue | EstimateSceneTime | CheckEpisodeBridge | RepairChoiceBeats | PatchScenes,
    Field(discriminator="action"),
]
ACTION = TypeAdapter(Action)


class Step(Model):
    turn: int = Field(ge=0)
    reply: Action


class RunRequest(Model):
    reveals: list[RevealRule] = Field(default_factory=list, max_length=20)
    base_version: int = Field(ge=0)
    instruction: str = Field(default="", max_length=2400)
    locked_scenes: list[Name] = Field(default_factory=list, max_length=96)
