# Novel to Short Drama Agent

Turn a short story into an English screenplay for a continuous film or an episodic series. A writer adapts the source into scenes and dialogue. A critic checks continuity and asks for specific rewrites before approval. The approved script can also be exported as shot-by-shot video prompts.

[Open the deployed agent on Google Cloud Run](https://novel-to-short-drama-agent-git-628915994859.europe-west1.run.app)

## Three tasks for the grader

1. **Inspect a finished episode.** On the home page, click **Open sample episode**. In episode 1 of O. Henry’s *The Gift of the Magi*, the summary shows **60s · 30 shots**. Expand the first shot to see its duration, first-frame prompt and video prompt. This recorded example works without model credentials.
2. **Adapt a new story.** Open the home page in a new tab and paste the story below. Select **Episodic series**, enter **1** episode and **30** seconds, then click **Generate screenplay**. Expand **Editorial decisions** under **Agent activity** to see the writer and critic at work. When approved, the page displays one English episode with scene settings, actions and dialogue.

   > The last ferry was boarding. Mira tore her ticket in two to mark it used. At the gate she put the halves side by side. The clerk recognized the stamp and waved her aboard.

3. **Request a targeted rewrite.** Below the approved script from task 2, open **Request a revision**. Paste “Keep the ending, but have the clerk say ‘Last boat tonight’ before waving Mira aboard.” Click **Revise screenplay**. When the revision is approved, check the new script for the clerk’s line and Mira boarding the ferry. Refresh the page to reopen the revised script.

## Course concepts

| Concept | How the agent uses it | Implementation |
| --- | --- | --- |
| Structured output | Validates model replies as typed scene plans, drafts and review decisions. | [models.py](backend/models.py) |
| Guardrails | Checks source references, episode duration and locked scenes before accepting changes. | [checks.py](backend/checks.py) |
| RunContext / State | Loads the source, current draft and revision constraints for each turn. Each project retains its runs and approved versions. | [editorial.py](backend/editorial.py), [store.py](backend/store.py) |
| Dynamic instructions | Changes the model’s instructions for an opening plan or a critic’s review. | [model_calls.py](backend/model_calls.py) |
| Generator/Critic pattern | The writer submits scenes. The critic can return them for repair or approve the version. | [harness.py](backend/harness.py) |
| Offline evaluation | Checks an exported script against annotated passages and the requested timing of a reveal. | [evaluate.py](backend/evaluate.py), [gold cases](data/the-gift-of-the-magi/evaluation/magi-gold.json) |
| LLM-as-a-judge | Grades a finished screenplay against its source and a fixed rubric. Each verdict includes a reason and cited beats. | [rubric_eval.py](backend/rubric_eval.py), [run the judge](docs/EVALUATION.md#independent-llm-evaluation-of-a-finished-screenplay) |

## Run locally

With Python 3.11+ and uv installed, run these commands from the repository root.

```sh
uv sync --frozen
uv run uvicorn app:app --host 127.0.0.1 --port 8000
```

Open [the local app](http://127.0.0.1:8000/). For live writing and revision, enable Vertex AI in your Google Cloud project, run `gcloud auth application-default login`, and set `VERTEXAI_PROJECT` to your project ID before starting the server.

Cloud Run uses a private Cloud Storage bucket for project history, approved screenplays and video prompts. Set `DRAMA_GCS_BUCKET` to the bucket name and grant the runtime service account Storage Object User on that bucket. Each project is saved as a compressed SQLite snapshot after a successful write. Local development uses the existing SQLite file by default.

To replay the recorded adaptation, score it and run the Python tests:

```sh
uv run python -m novel_to_drama demo --with-opening --out output/demo
uv run python -m novel_to_drama eval output/demo/season.json
uv run pytest -q
```

[Story files for upload](data/README.md) · [Example screenplay](data/the-gift-of-the-magi/outputs/script.md) · [Evaluation results](docs/EVALUATION.md)

**Credits.** The sample adapts [O. Henry’s original story](https://en.wikisource.org/w/index.php?title=The_Four_Million/The_Gift_of_the_Magi&oldid=13321101). Editorial and shot-planning guidance draws on Miller, [ZenStory](https://github.com/zenstory-ai/drama-skills), [Emma](https://github.com/adoria111/emma-screenwriting-skills) and [Shuohao](https://github.com/eternityspring/shuohao-skills). The Vertex AI setup follows [NBA On-Court Research](https://github.com/Qrange77/nba-game-lab).
