import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from . import PROJECT_NAME
from .book import MAX_BYTES, Problem, read_book
from .generate import adapt
from .demo import replay
from .harness import Harness, public_run
from .models import RunRequest, Settings, Step
from .render import write_exports
from .store import Store
from .production import Profile, build_episode, prompt_markdown


def show(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(prog="python -m novel_to_drama", description=PROJECT_NAME)
    parser.add_argument("--db", help="SQLite database path")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Replay and export the offline Magi example")
    demo.add_argument("--out", default="output/magi-demo")
    demo.add_argument("--with-revision", action="store_true", help="Replay all three approved versions")
    demo.add_argument("--with-opening", action="store_true", help="Replay through the revised premiere opening")
    evaluate = commands.add_parser("eval", help="Evaluate the exported season")
    evaluate.add_argument("season", type=Path, help="Path to an exported season.json")
    method = evaluate.add_mutually_exclusive_group()
    method.add_argument("--gold", type=Path, help="Optional story-specific gold cases (JSON)")
    method.add_argument("--judge", action="store_true", help="Grade the final screenplay with an LLM and a fixed rubric")
    evaluate.add_argument("--source", type=Path, help="Original PDF or TXT for --judge")
    evaluate.add_argument("--note", default="", help="User's adaptation or revision instructions for --judge")
    evaluate.add_argument("--judge-model", help="Override the configured model for this evaluation only")
    new = commands.add_parser("adapt", help="Start an adaptation from PDF or TXT")
    new.add_argument("file", type=Path)
    new.add_argument("--episodes", type=int, default=3)
    new.add_argument("--seconds", type=int, default=60)
    new.add_argument("--note", default="")
    new.add_argument("--engine", choices=["api", "chat"], default="api", help="Automatic generation or manual developer handoff")
    edit = commands.add_parser("revise", help="Revise an approved version")
    edit.add_argument("project")
    edit.add_argument("--base", type=int, required=True)
    edit.add_argument("--note", required=True)
    edit.add_argument("--lock", action="append", default=[])
    for command in (new, edit):
        command.add_argument("--reveals", type=Path, help="Timed reveal rules in JSON")
    for cmd in ("packet", "status"):
        commands.add_parser(cmd).add_argument("run")
    step = commands.add_parser("step", help="Submit a structured model reply")
    step.add_argument("run")
    step.add_argument("--turn", type=int, required=True)
    step.add_argument("file", type=Path)
    exp = commands.add_parser("export")
    exp.add_argument("project")
    exp.add_argument("--version", type=int, required=True)
    exp.add_argument("--out", required=True)
    prompts = commands.add_parser("video-prompts", help="Direct one approved episode and export its prompts")
    prompts.add_argument("project")
    prompts.add_argument("--version", type=int, required=True)
    prompts.add_argument("--episode", type=int, required=True)
    prompts.add_argument("--target", choices=["generic", "minimax-h3"], default="generic")
    prompts.add_argument("--aspect", choices=["16:9", "9:16"], default="16:9")
    prompts.add_argument("--out", required=True, type=Path)
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "eval":
        content = json.loads(args.season.read_text(encoding="utf-8"))
        if args.judge:
            from .model_calls import ChatModel
            from .rubric_eval import grade_export
            if not args.source:
                parser.error("--judge requires --source with the original PDF or TXT.")
            with args.source.open("rb") as fp:
                book = read_book(fp.read(MAX_BYTES + 1), args.source.name)
            model = ChatModel()
            if args.judge_model:
                model.model = args.judge_model
            report = grade_export(content, book, args.note, model)
            show(report)
            if report["passed"] != report["total"]:
                sys.exit(1)
            return
        if args.source or args.note or args.judge_model:
            parser.error("--source, --note and --judge-model require --judge.")
        from .evaluate import assess
        from .models import Season
        from .review import reveal_checks
        from .demo import MAGI
        season = content.get("season", content)
        reference = json.loads((MAGI / "demo" / "magi-session.json").read_text())
        cases = None if content.get("source_sha256") == reference["source_sha256"] else []
        if args.gold:
            cases = json.loads(args.gold.read_text(encoding="utf-8"))
        report = assess(season, cases)
        checks = reveal_checks(Season.model_validate(season), content.get("reveals", []))
        report["reveal_checks"] = checks
        report["passed"] += sum(row["passed"] for row in checks)
        report["total"] += len(checks)
        if not report["total"]:
            raise ValueError("Supply --gold for this story or evaluate an export with reveal rules.")
        show(report)
        if report["passed"] != report["total"]:
            sys.exit(1)
        return
    if args.command == "serve":
        import uvicorn
        from .api import create_app
        uvicorn.run(create_app(args.db), host="127.0.0.1", port=args.port)
        return
    reveals = json.loads(args.reveals.read_text(encoding="utf-8")) if getattr(args, "reveals", None) else []
    store = Store(args.db)
    h = Harness(store)
    if args.command == "demo":
        run = replay(h, args.with_revision, args.with_opening)
        with store.session() as db:
            write_exports(args.out, store.version(db, run["project"], run["version"]),
                          store.project(db, run["project"])["book"])
        show({"project": run["project"], "run": run["id"], "version": run["version"],
              "mode": run["origin"], "output": str(Path(args.out).resolve())})
    elif args.command == "adapt":
        with args.file.open("rb") as fp:
            book = read_book(fp.read(MAX_BYTES + 1), args.file.name)
        settings = Settings(episodes=args.episodes, seconds=args.seconds)
        request = RunRequest(base_version=0, instruction=args.note, reveals=reveals)
        if args.engine == "chat":
            project = store.add(book, settings)
            show(h.start(project, request, "model_session"))
        else:
            print(adapt(h, book, settings, request), end="")
    elif args.command == "video-prompts":
        pack = build_episode(store, args.project, args.version, args.episode,
                             Profile(target=args.target, aspect=args.aspect))
        args.out.mkdir(parents=True, exist_ok=True)
        stem = f"EP{args.episode:02d}-v{args.version}-{args.target}-{args.aspect.replace(':', 'x')}"
        (args.out / (stem + ".json")).write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
        (args.out / (stem + ".md")).write_text(prompt_markdown(pack), encoding="utf-8")
        if args.target == "minimax-h3":
            (args.out / (stem + "-text-only.md")).write_text(prompt_markdown(pack, standalone=True), encoding="utf-8")
        show({"output": str(args.out.resolve()), "episode": args.episode, "seconds": pack["seconds"]})
    elif args.command == "revise":
        show(h.start(args.project, RunRequest(base_version=args.base, instruction=args.note,
                                              locked_scenes=args.lock, reveals=reveals), "model_session"))
    elif args.command == "packet":
        show(h.packet(args.run))
    elif args.command == "step":
        action = json.loads(args.file.read_text(encoding="utf-8"))
        show(h.step(args.run, Step(turn=args.turn, reply=action)))
    elif args.command == "export":
        with store.session() as db:
            write_exports(args.out, store.version(db, args.project, args.version),
                          store.project(db, args.project)["book"])
        show({"output": str(Path(args.out).resolve())})
    else:
        with store.session() as db:
            show(public_run(store.run(db, args.run)))


def cli():
    try:
        main()
    except (Problem, OSError, ValidationError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    cli()
