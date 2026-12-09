"""Replay an approved three-episode production through the current prompt renderer."""
import json

from .book import Problem
from .demo import MAGI
from .models import Season
from .production import TimedPlan, VisualBible, check_assets, checked_shots
from .review import reveal_checks


def sample_episode(profile, number=1):
    sample = json.loads((MAGI / "demo" / "magi-performance.json").read_text(encoding="utf-8"))
    season = Season.model_validate(sample["season"])
    episode = next((ep for ep in season.episodes if ep.number == number), None)
    if episode is None:
        raise Problem("Episode not found in this sample.", 404)
    scenes = [scene for ep in season.episodes for scene in ep.scenes]
    bible = VisualBible(assets=sample["assets"])
    check_assets(bible, {scene.id for scene in scenes})
    names = dict.fromkeys([*season.characters, *(b.speaker for s in scenes for b in s.beats if b.speaker)])
    speakers = {name: i for i, name in enumerate(names, 1)}
    rules = [{**rule, "first": result["first"]} for rule, result in
             zip(sample["reveals"], reveal_checks(season, sample["reveals"]))]
    rendered = []
    for scene in episode.scenes:
        assets = {a.id: a.model_dump() for a in bible.assets if scene.id in a.scenes}
        plan = TimedPlan.model_validate(sample["plans"][scene.id])
        shots = checked_shots(plan, scene.model_dump(), assets, profile, speakers, number, rules)
        rendered.append({"setting": scene.setting, "seconds": scene.seconds, "sources": scene.sources,
                         "scene": scene.id, "shots": shots})
    used = {r["asset"] for s in rendered for shot in s["shots"] for r in shot["reference_plan"]}
    return {"project": "sample", "version": sample["version"], "title": season.title, "episode": number,
            "episode_title": episode.title, "profile": profile.model_dump(), "origin": "reviewed workflow recording",
            "seconds": sum(s["seconds"] for s in rendered), "assets": [a.model_dump() for a in bible.assets if a.id in used],
            "scenes": rendered}
