from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, Body, Depends, Header, Query, FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse

from . import PROJECT_NAME
from fastapi.staticfiles import StaticFiles

from .studio_trace import run_production, start_production, video_state
from .activity import progress, resume, run_writer
from .book import MAX_BYTES, Problem, read_book
from .checks import scenes_by_id
from .generate import adapt_version, screenplay
from .demo import EXAMPLES, replay
from .harness import Harness, public_run
from .models import RunRequest, Settings, Step
from .render import exports
from .store import Store
from .production import Profile, build_episode, prompt_markdown


def create_app(db_path=None, model=None):
    app = FastAPI(title=PROJECT_NAME, version="0.1", docs_url=None, redoc_url=None)
    store = Store(db_path or None)
    harness = Harness(store)
    app.mount("/studio-assets", StaticFiles(directory=Path(__file__).resolve().parents[1] / "frontend" / "assets"), name="studio-assets")

    @app.get("/studio/history")
    def history():
        with store.session() as db:
            return [dict(r) for r in db.execute("""
                SELECT r.id, r.project, json_extract(r.state,'$.started_at') AS started,
                       json_extract(r.state,'$.status') AS status,
                       coalesce(json_extract(v.result,'$.season.title'),json_extract(p.book,'$.filename')) AS title
                FROM runs r JOIN projects p ON p.id=r.project LEFT JOIN versions v ON v.run=r.id
                WHERE json_extract(r.state,'$.origin')='studio'
                ORDER BY r.rowid DESC""")]

    @app.exception_handler(Problem)
    async def on_problem(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @app.get("/", response_class=HTMLResponse)
    def home():
        return (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")

    @app.get("/studio.js", include_in_schema=False)
    def studio_script():
        return FileResponse(Path(__file__).resolve().parents[1] / "frontend" / "studio.js",
                            media_type="text/javascript")

    @app.get("/sample/source.pdf", include_in_schema=False)
    def sample_source():
        path = EXAMPLES / "the-gift-of-the-magi.pdf"
        return FileResponse(path, media_type="application/pdf", filename=path.name)

    def read_upload(file):
        return read_book(file.file.read(MAX_BYTES + 1), Path(file.filename or "novel.pdf").name)

    def format_settings(episodes: int = Query(3, ge=1, le=8), seconds: int = Query(60, ge=20, le=180),
                        format: Literal["film", "series"] = "series"):
        return Settings(episodes=1 if format == "film" else episodes, seconds=seconds, automatic_runtime=format == "film")

    def generate_from_book(book, background, accept, settings):
        if "application/vnd.drama.run+json" in accept:
            project = store.add(book, settings)
            run = harness.start(project, RunRequest(base_version=0), "studio")
            background.add_task(run_writer, harness, run["id"], model)
            return JSONResponse(progress(store, run["id"]), status_code=202, background=background)

        project, version, season = adapt_version(harness, book, settings, model=model)
        return PlainTextResponse(screenplay(season), headers={"X-Project-Id": project,
                                 "X-Screenplay-Version": str(version), "X-Episodes": str(len(season["episodes"]))})

    @app.post("/screenplay", response_class=PlainTextResponse)
    def generate(background: BackgroundTasks, text: str = Body(media_type="text/plain"), accept: str = Header(""), settings: Settings = Depends(format_settings)):
        return generate_from_book(read_book(text.encode("utf-8"), "story.txt"), background, accept, settings)

    @app.post("/screenplay/upload", response_class=PlainTextResponse)
    def generate_upload(background: BackgroundTasks, file: UploadFile = File(...), accept: str = Header(""), settings: Settings = Depends(format_settings)):
        return generate_from_book(read_upload(file), background, accept, settings)

    @app.get("/runs/{run_id}/activity")
    def run_activity(run_id: str):
        return JSONResponse(progress(store, run_id), headers={"Cache-Control": "no-store"})

    @app.post("/runs/{run_id}/retry", status_code=202)
    def retry_run(run_id: str, background: BackgroundTasks):
        resume(store, run_id)
        background.add_task(run_writer, harness, run_id, model)
        return progress(store, run_id)

    def pack_response(pack):
        return {"pack": pack, "markdown": prompt_markdown(pack),
                "standalone_markdown": prompt_markdown(pack, standalone=True)}

    @app.post("/projects/{project}/versions/{n}/episodes/{number}/video-prompts")
    def video_prompts(project: str, n: int, number: int, profile: Profile, background: BackgroundTasks, accept: str = Header("")):
        if "application/vnd.drama.run+json" in accept:
            run = start_production(store, project, n, number, profile)
            background.add_task(run_production, store, run, project, n, number, profile, model)
            return JSONResponse(video_state(store, run), status_code=202, background=background)
        return pack_response(build_episode(store, project, n, number, profile, model))

    @app.get("/video-runs/{run}")
    def video_progress(run: str):
        return JSONResponse(video_state(store, run), headers={"Cache-Control": "no-store"})

    @app.get("/video-runs/{run}/result")
    def video_result(run: str):
        return pack_response(video_state(store, run, include_result=True))

    @app.get("/projects/{project}/versions/{n}/video-runs")
    def video_history(project: str, n: int):
        with store.session() as db:
            return [dict(r) for r in db.execute("SELECT id,episode,status,started FROM video_runs WHERE project=? AND version=? ORDER BY rowid DESC", (project,n))]

    @app.get("/sample/video-prompts")
    def sample(number: int = 1, target: Literal["generic", "minimax-h3"] = "generic", aspect: Literal["16:9", "9:16"] = "16:9"):
        from .production_sample import sample_episode
        pack = sample_episode(Profile(target=target, aspect=aspect), number)
        return {"pack": pack, "markdown": prompt_markdown(pack),
                "standalone_markdown": prompt_markdown(pack, standalone=True)}

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/demo", status_code=201)
    def demo(with_revision: bool = False, with_opening: bool = False):
        return replay(harness, with_revision, with_opening)

    @app.post("/projects", status_code=201)
    def upload(file: UploadFile = File(...), episodes: int = Form(3, ge=1, le=8),
               seconds: int = Form(60, ge=20, le=180)):
        book = read_upload(file)
        pid = store.add(book, Settings(episodes=episodes, seconds=seconds))
        return {"id": pid, "head": 0, "passage_count": len(book["passages"]), "source_sha256": book["sha256"]}

    @app.get("/projects/{project}")
    def project_info(project: str):
        with store.session() as db:
            p = store.project(db, project)
        return {"id": p["id"], "head": p["head"], "settings": p["settings"],
                "source": p["book"]["filename"], "passage_count": len(p["book"]["passages"])}

    @app.get("/projects/{project}/passages/{ref}")
    def passage(project: str, ref: str):
        with store.session() as db:
            book = store.project(db, project)["book"]
        for item in book["passages"]:
            if item["id"] == ref:
                return item
        raise Problem("Passage not found.", 404)

    @app.post("/projects/{project}/runs", status_code=201)
    def start(project: str, req: RunRequest, background: BackgroundTasks, accept: str = Header("")):
        if "application/vnd.drama.run+json" in accept:
            run = harness.start(project, req, "studio")
            background.add_task(run_writer, harness, run["id"], model)
            return JSONResponse(progress(store, run["id"]), status_code=202, background=background)
        return harness.start(project, req, "model_session")

    @app.get("/runs/{run_id}")
    def show_run(run_id: str):
        with store.session() as db:
            return public_run(store.run(db, run_id))

    @app.get("/runs/{run_id}/packet")
    def packet(run_id: str):
        return harness.packet(run_id)

    @app.post("/runs/{run_id}/steps")
    def step(run_id: str, body: Step):
        return harness.step(run_id, body)

    @app.get("/projects/{project}/versions/{n}")
    def version(project: str, n: int):
        with store.session() as db:
            return store.version(db, project, n)

    @app.get("/projects/{project}/versions/{n}/screenplay", response_class=PlainTextResponse)
    def approved_screenplay(project: str, n: int):
        return screenplay(version(project, n)["season"])

    @app.get("/projects/{project}/versions/{n}/episodes/{number}")
    def episode(project: str, n: int, number: int):
        episodes = version(project, n)["season"]["episodes"]
        if number < 1 or number > len(episodes):
            raise Problem("Episode not found in this version.", 404)
        return episodes[number - 1]

    @app.get("/projects/{project}/versions/{n}/changes")
    def changes(project: str, n: int):
        cur = version(project, n)
        parent = cur["parent"]
        old = version(project, parent)["season"] if parent else None
        left, right = scenes_by_id(old), scenes_by_id(cur["season"])
        changed = [{"scene": sid, "before": left.get(sid), "after": right.get(sid)}
                   for sid in sorted(left.keys() | right.keys()) if left.get(sid) != right.get(sid)]
        return {"version": n, "base_version": parent, "scenes": changed}

    @app.get("/projects/{project}/versions/{n}/export/{name}")
    def export(project: str, n: int, name: str):
        with store.session() as db:
            result = store.version(db, project, n)
            book = store.project(db, project)["book"]
        files = exports(result, book)
        if name not in files:
            raise Problem("Available exports: script.md, outline.json, voice.json, season.json and storyboard.json.", 404)
        if name == "script.md":
            return PlainTextResponse(files[name], media_type="text/markdown")
        return files[name]

    return app
