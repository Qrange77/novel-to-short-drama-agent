# Novel to Short Drama Agent

Adapt a short story into an English short film or episodic screenplay. The writer chooses the dramatic beats. The critic checks those beats against the story, the requested revisions, and the action an actor would have to perform. A local Python service routes their turns and saves approved versions in SQLite.

## Paste a story

Open the running app, upload a text-based PDF or UTF-8 TXT file (or paste the novel text), and select **Generate screenplay**. The writer and critic work in the background. After upload, **Agent activity** shows the parsed source, current role and timestamped actions. Expand a step to read the episode goals, validation checks or scene-specific revision requests. Refresh the run URL to reconnect. The page displays the approved English screenplay with episode headings, scene settings, actions and dialogue. The studio defaults to a continuous film. A timing editor reads the source before drafting, estimates spoken words, physical action and purposeful pauses by dramatic turn, and cites the passages behind each estimate. The writer and critic receive the breakdown. The approved scene durations can differ from that estimate. Select **Episodic series** to specify an episode count and time per episode instead.

The agent workspace shows timed calls, their input and output previews, review decisions and nested production work. Select a node to inspect it. The project sidebar restores writing runs. Production runs have their own reconnectable URLs and appear under the approved version. Reusing a completed production stage shows a cache result.

### One-time setup for the project owner

Use Python 3.11 or later and uv. The writer and critic both call Google Vertex AI through LiteLLM, following [NBA On-Court Research](https://github.com/Qrange77/nba-game-lab/tree/a5c2931d1c21eb966a77a933b7246a02c62f25b1). On a workstation where that project already works, use the same Google Cloud project and application-default credentials (ADC).

For a first local setup, use a Google Cloud project with Vertex AI enabled and a principal permitted to call the model. Run `gcloud auth application-default login`. Set `VERTEXAI_PROJECT` to the Google Cloud project ID if it is not already available to the model client. On Cloud Run, assign a runtime service account with Vertex AI access. Authentication stays on the server. The story and editorial context are sent to Vertex AI.

```sh
uv sync --frozen
uv run uvicorn app:app --host 127.0.0.1 --port 8000 --reload --reload-dir backend
```

Open **http://127.0.0.1:8000/**. The English frontend is served directly from `frontend/index.html`.

| Model setting | Behavior |
|---|---|
| Default | `vertex_ai/gemini-3.5-flash-lite` in `global` |
| Override | `DRAMA_MODEL` takes precedence over the reference project's `NBA_RESEARCH_MODEL`. Supply a Vertex model ID including the `vertex_ai/` prefix. |
| Rate limit | Up to four attempts for a model call, with exponential backoff and jitter. Stored tool actions are executed after a successful response. |
 
Applications can upload a multipart `file` to `POST /screenplay/upload` or send the raw UTF-8 story to `POST /screenplay` with `Content-Type: text/plain`. Pass `?format=film` for automatic whole-story timing. Existing API callers default to the three-episode series preset. A successful synchronous response contains the finished screenplay as plain text. Each model action is validated and up to two corrections are requested for an invalid action. If the review ends without approval, the request returns an error.

### Example and development tools

Open [The Gift of the Magi](data/reviewed/script.md) for an annotated example. To replay it offline and run regression tests:

```sh
uv sync --frozen
uv run python -m novel_to_drama demo --with-opening --out output/demo
uv run python -m novel_to_drama eval output/demo/season.json
uv run pytest -q
```

The demo uses recorded editorial decisions. A new story uses the configured model. For file-based input, `uv run python -m novel_to_drama adapt my-story.txt` prints the screenplay to standard output. The optional developer handoff (`--engine chat`, `packet`, `step`) exposes individual model turns for debugging or coursework.

Inputs can be UTF-8 TXT or a PDF with selectable text. Timed series support 1–8 episodes of 20–180 seconds. Continuous films use story-based timing. Both formats accept up to 8 MiB, 100 PDF pages and 65,000 extracted characters. Run OCR before importing a scan. Source passages retain their original language. The writer, critic, interface and bundled deliverables use English.

## What happens during a run

| Step | Responsibility | Inspectable result |
|---|---|---|
| Plan | The writer gives each episode a goal, choice and consequence, and identifies the scene and beat of the choice. | The critic sees the actual beat next to the planned choice and cumulative scene budgets. A specified beat that no longer exists blocks approval. |
| Draft | The writer cites passages, separates dialogue, inner voice, offscreen speech, actions and sound, and declares knowledge at scene boundaries. | Pydantic validates action shapes. Python checks sources, episode budgets, knowledge dependencies and scene locks. |
| Review continuity | The critic uses `trace_prop` to cite actual beats and describe the state each requires and leaves behind. | The engine compares successive states. A conflict carries both quotations and prevents approval. After changing the cited beat, the writer sends the scene back for a fresh trace. |
| Review dialogue | The critic inspects lines alongside adjacent action and considers what each listener needs to hear. | A spoken draft requires an evidenced line reading with listener, intention, consequence of deletion and a keep, cut or rewrite decision. A requested change goes back to the writer. |
| Review the request | The writer translates timed reveals into named episode rules; callers can also supply rules directly. The critic checks semantic coverage against the instruction. | Deterministic checks scan what is visible or audible and return the first matching scene, beat and quote. Local checks recognize phrase variants and common dollar expressions. |
| Repair and publish | The critic returns findings; the writer uses `rewrite_scenes` for local repairs. Approval includes evidence for continuity, dialogue, pacing and the request. | SQLite commits the version and its run together. The season export includes the screenplay, review, plan, resulting prop traces and reveal checks. |

Source lookup, staging, dialogue inspection, adjacent-episode comparisons and time estimation are available during model turns. Staging expires when its scene changes. The critic interprets intentions, flashbacks, callbacks and unlisted paraphrases. The accuracy of its state labels and judgments depends on the model. The engine verifies that cited beats exist and match their quotations.

## Request a revision

```sh
uv run python -m novel_to_drama revise PROJECT_ID --base 1 --lock E03-S03 \
  --note "First show the hair-sale price in episode two."
```

To specify the acceptance rule yourself, add `--reveals rules.json` to `revise` or `adapt`. For example:

```json
[{"name":"Hair-sale proceeds","episode":2,"forms":["$20","two tens"]}]
```

The rule means that the first matching beat must occur in episode two. It applies to actions as well as spoken lines. The matcher recognizes forms such as “two ten-dollar bills”. Select forms that distinguish your event from unrelated conversations. Rules carry forward to later revisions. A caller can override a rule by name. A writer can reinterpret an inherited rule on the first draft of a new instructed revision; an explicitly supplied rule takes precedence. Free-form instructions are also checked by the critic. Hidden implications still require editorial judgment.

## Outputs and interfaces

| Location | Contents |
|---|---|
| `app.py` | ASGI server entry point |
| `frontend/` | Browser form and screenplay display |
| `docs/` | Evaluation and reproduction notes |
| `scripts/` | Run the reference evaluation using `uv run python scripts/check_example.py` |
| `backend/` | Models, writer/critic instructions, routing, editorial tools, storage, evaluation, CLI and HTTP service |
| `data/examples/` | English source, replay fixtures and source-specific gold cases for the Magi example; independent ferry example |
| `data/reviewed/` | Approved Magi screenplay, outline, voice cues, storyboard and structured season |
| `test/` | Behavioral tests, including independent stories, failure cases, version conflicts, and locked-scene repairs |
| `novel_to_drama/` | Public Python imports and the `python -m novel_to_drama` command |
| `pyproject.toml`, `uv.lock` | Project dependencies and tested resolution |
| `submission.json` | Submission metadata. Fill the approved course track and deployed URL before submission. |

Start the HTTP service with `uv run uvicorn app:app --host 127.0.0.1 --port 8000 --reload --reload-dir backend`. Its OpenAPI schema is available at `http://127.0.0.1:8000/openapi.json`. Upload at `POST /projects`, create a run at `POST /projects/{id}/runs`, read `GET /runs/{id}/packet` and submit actions to `POST /runs/{id}/steps`. Read approved episodes, changes and exports under `/projects/{id}/versions/{n}`.

Run `python -m novel_to_drama --help` to list the available commands. Pass `--db PATH` before the subcommand to select a database. The CLI also reads `NOVEL_TO_DRAMA_DB`, then `MAGI_DB`. A fresh directory uses `.novel-to-drama/local.sqlite`; the original database in `.magi/local.sqlite` is reused if it is the only one present.

## Source and method credits

The example adapts O. Henry's *The Gift of the Magi*, collected in *The Four Million* (1906). The supplied English PDF uses local passage and page references. The screenplay and supporting fixtures are original adaptations. [Source text](https://en.wikisource.org/w/index.php?title=The_Four_Million/The_Gift_of_the_Magi&oldid=13321101)

The editorial workflow draws on Miller's head-writer and storyboarding methods, ZenStory's scene development, Emma's dialogue and episode-hook reviews, and Shuohao's dialogue timing. These methods are implemented as Python tools. [ZenStory](https://github.com/zenstory-ai/drama-skills/tree/main/skills/short-drama-write) · [Emma dialogue](https://github.com/adoria111/emma-screenwriting-skills/tree/main/skills/em-dialogue) · [Emma hooks](https://github.com/adoria111/emma-screenwriting-skills/tree/main/skills/em-episode-hooks) · [Shuohao](https://github.com/eternityspring/shuohao-skills/tree/main/skills/novel-script)

## Generate video prompts

After **Generate screenplay**, choose an episode, video model and frame in **Video prompts**.
The default is realistic live action in 16:9 with the approved English dialogue. Expand a shot to see
its reference-image order, first-frame prompt and video prompt. Copy one prompt or download the episode
as Markdown or JSON. The URL fragment reopens the approved version in the same local database.
**Open sample episode** opens a reviewed three-episode adaptation of *The Gift of the Magi*.
Select episodes 1–3 to inspect 30, 31 and 29 cuts respectively. Each episode runs 60 seconds.
The recording supports both targets and aspect ratios without credentials. Choose **Text only**
for prompts that can be pasted without images, or **With reference images** to get ordered attachment slots.
The [recorded screenplay, assets and directed shots](data/examples/magi-performance.json) also include
the review findings that sent scenes back to the director. The earlier 13-shot opening remains in the archived V4 export.

The screenplay endpoint returns the approved script as plain text and includes its project ID,
version and episode count in the response headers `X-Project-Id`, `X-Screenplay-Version` and `X-Episodes`.
Send `{"target":"minimax-h3","aspect":"16:9"}` to
`POST /projects/{id}/versions/{version}/episodes/{number}/video-prompts`.
The response contains the structured `pack`, its reference-aware `markdown` and its `standalone_markdown` export. For CLI export:

```sh
uv run python -m novel_to_drama video-prompts PROJECT_ID --version 1 --episode 1 --target minimax-h3 --out output/prompts
```

The visual designer reads the approved season and creates reusable, scene-scoped character looks,
locations and prop states. The director reads each scene, earlier staging, applicable looks,
the preceding scene ending and reveal rules. The director chooses cuts, budgets time and sets
cue windows. Python checks beat coverage, cue order and duration, reference scope, identical
spoken words and early reveal phrases before the critic reviews the actual rendered prompts for
acting, staging, story fidelity and continuity. A failed review returns specific notes to the
director. Approved scenes and the visual bible are checkpointed in SQLite, so retrying a partial
episode reuses completed stages. Each screenplay version has its own checkpoints. Concurrent
requests for an active stage receive HTTP 409. An abandoned claim expires after 30 minutes.

The generic export uses natural-language prompts. The H3 export supplies ordered picture slots
for manual attachment and distinguishes clip length from edit length when a cut is under four seconds.
Reference entries describe the required images. Supply matching images in the video workflow.
The writer establishes the opening relationship, want, and obstacle in visible action or audible speech.
The director maps each action beat to timed changes in a camera-visible body part or prop. A cut typically
lasts 1–2.5 seconds. Dialogue and sustained actions may run longer with a reason. Python checks timeline
boundaries and speaking time. The critic checks whether the movement can actually be filmed in that time,
cites one visible change per shot, and can request a local repair. The ending of each useful edit and the
generated clip duration are exported separately. The acting and continuity rubrics draw on ZenStory’s
[performance timing](https://github.com/zenstory-ai/drama-skills/blob/main/skills/short-drama-video-prompts/references/performance-action-timing.md)
and [camera and audio continuity](https://github.com/zenstory-ai/drama-skills/blob/main/skills/short-drama-video-prompts/references/camera-audio-continuity.md).

Both exports stop at text delivery. The only provider used here is the configured writing model.
The H3 formatting follows the [ZenStory model card](https://github.com/zenstory-ai/drama-skills/blob/main/skills/short-drama-video-prompts/references/minimax-h3.md).
