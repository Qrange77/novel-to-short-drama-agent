import json
import sys

import pytest

from backend import model_calls
from backend.__main__ import main
from backend.book import Problem, read_book
from backend.demo import EXAMPLES, MAGI
from backend.rubric_eval import RUBRIC, grade_export


EXPORT = MAGI / "outputs" / "season.json"
SOURCE = EXAMPLES / "the-gift-of-the-magi.pdf"


class ControlledJudge:
    model = "test-grader"

    def __init__(self, change=None):
        self.change = change

    def __call__(self, packet):
        assert "review" not in packet and "editorial_review" not in packet
        assert "takeaway" not in packet["screenplay"][0]
        rows = [{"title": title, "pass": title != "Continuity", "reason": "Test judgment.",
                 "evidence": [{"scene": "E01-S01", "beat": 1}], "source_passages": ["P001"]}
                for title in packet["rubric"]]
        if self.change:
            self.change(rows)
        return json.dumps({"criteria": rows})


def test_judge_cli_returns_auditable_report_for_failed_criterion(monkeypatch, capsys):
    monkeypatch.setattr(model_calls, "ChatModel", ControlledJudge)
    monkeypatch.setattr(sys, "argv", ["app", "eval", str(EXPORT), "--judge", "--source", str(SOURCE),
                                      "--note", "Show the proceeds in episode two.", "--judge-model", "independent"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["model"] == "independent" and (report["passed"], report["total"]) == (3, 4)
    assert report["request"]["reveals"] and report["request"]["instruction"]
    original = json.loads(EXPORT.read_text())["season"]["episodes"][0]["scenes"][0]
    assert report["criteria"][0]["evidence"][0]["quote"] == original["beats"][0]["text"]


@pytest.mark.parametrize("change", [
    lambda rows: rows.pop(),
    lambda rows: rows.append(rows[0]),
    lambda rows: rows[0]["evidence"][0].update(beat=99),
    lambda rows: rows[0].update(source_passages=["unknown"]),
])
def test_invalid_verdict_is_never_scored(change):
    data = json.loads(EXPORT.read_text())
    book = read_book(SOURCE.read_bytes(), SOURCE.name)
    with pytest.raises(Problem):
        grade_export(data, book, "", ControlledJudge(change))


def test_bare_season_and_wrong_source():
    data = json.loads(EXPORT.read_text())
    book = read_book(SOURCE.read_bytes(), SOURCE.name)
    report = grade_export(data["season"], book, "", ControlledJudge())
    assert {row["title"] for row in report["criteria"]} == RUBRIC.keys() - {"Request compliance"}
    with pytest.raises(Problem, match="does not match"):
        grade_export(data, {**book, "sha256": "wrong"}, "", None)
