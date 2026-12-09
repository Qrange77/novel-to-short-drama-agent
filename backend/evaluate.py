import json
import re

from .demo import MAGI
from .review import matches


def assess(season, cases=None):
    """Score story-specific anchors using only visible and audible beats."""
    if cases is None:
        cases = json.loads((MAGI / "evaluation" / "magi-gold.json").read_text(encoding="utf-8"))
    results = []
    for case in cases:
        first = None
        for ep in season["episodes"]:
            for scene in ep["scenes"]:
                def hit(beat):
                    if "forms" in case:
                        return any(matches(beat["text"], form) for form in case["forms"])
                    return re.search(case["pattern"], beat["text"], re.IGNORECASE)
                if any(hit(b) for b in scene["beats"]):
                    first = (ep["number"], scene)
                    break
            if first:
                break
        correct_ep = bool(first and (case["first_episode"] is None or first[0] == case["first_episode"]))
        supported = bool(first and set(first[1]["sources"]).intersection(case["pages"]))
        results.append({"test": case["name"], "passed": correct_ep and supported,
                        "first_scene": first[1]["id"] if first else None, "cites_expected_source": supported})
    return {"passed": sum(c["passed"] for c in results), "total": len(results), "cases": results}
