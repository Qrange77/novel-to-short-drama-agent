# Novel to Short Drama Agent

## User story

As a first-time filmmaker, I want to turn a short story into an English screenplay and shot-by-shot prompts so I can make a short drama with my video generation tools.

[Open the live app](https://novel-to-short-drama-agent-git-628915994859.europe-west1.run.app)

| Sample materials | Location |
| --- | --- |
| One-page PDFs for a quick test | [data/examples/](data/examples/) |
| Source PDF for *The Gift of the Magi* | [data/the-gift-of-the-magi/the-gift-of-the-magi.pdf](data/the-gift-of-the-magi/the-gift-of-the-magi.pdf) |
| Generated video | https://drive.google.com/drive/folders/1bjMuG_QN6AjvojqgdYW0BTvdaT97s13V?usp=sharing |

The linked video is an early render. I’m still refining the video generation workflow, which limits the visual quality of this version.

## Story sources and other stories to try

The six one-page PDFs in [data/examples/](data/examples/) are original English microfiction created for quick test runs. The demo PDF uses O. Henry’s *The Gift of the Magi* from the 1906 collection *The Four Million*. Its text was reformatted from [Wikisource, revision 13321101](https://en.wikisource.org/w/index.php?title=The_Four_Million/The_Gift_of_the_Magi&oldid=13321101).

To try another story, browse the [Wikisource short story collection](https://en.wikisource.org/wiki/Category:Short_stories), open an individual story, and choose **Download PDF**. For plain text, browse [Project Gutenberg’s Short Stories shelf](https://www.gutenberg.org/ebooks/bookshelf/634) and choose **Plain Text** on a book’s page. If it contains several stories, save just the one you want as a `.txt` file. **Upload a plain-text (.txt) file when possible.** When a PDF has an unusual layout, the app may miss passages or read them out of order.

## Try the workflow

Your project history is private to this browser profile. Keep the site cookie to reopen your projects. The bundled sample is available to everyone.

Click **Open sample episode** to explore *The Gift of the Magi* without credentials. Follow the Writer and Critic through a continuity fix in an earlier draft, then inspect the final three-episode screenplay, shot-review notes and 90 shots.

1. **Generate a screenplay.** For a quick run, upload [The Last Ferry (.txt)](data/examples/the-last-ferry.txt). Leave **Continuous short film** selected and click **Generate screenplay**. Open **Editorial decisions** to see the Critic’s verdict.
2. **Make the film shorter.** Note the scripted runtime, then enter `a little bit shorter` under **Request a revision**. Click **Revise screenplay** and check that the approved version has a shorter scripted runtime.
3. **Generate the shot list.** Below the approved screenplay, select **Full film** and click **Generate video prompts**. Expand a shot to see its duration, first-frame prompt and video prompt.

You can also upload the full [Magi PDF](data/the-gift-of-the-magi/the-gift-of-the-magi.pdf). Longer inputs can take several attempts because automatic retries and revision rounds are capped to control token usage. If **Resume from last step** appears, click it to continue from the saved step. You can retry again if the button reappears.

## Run locally

From the repository root, start the app with Python 3.11+ and uv.

```sh
uv sync --frozen
uv run uvicorn app:app --port 8000
```

Open [localhost:8000](http://127.0.0.1:8000/). For live generation, enable Vertex AI, run `gcloud auth application-default login`, and set `VERTEXAI_PROJECT` to your Google Cloud project ID before starting the server.

[Design and course concepts](DESIGN.md) · [Evaluation and results](docs/EVALUATION.md) · [Sample stories](data/README.md) · [Example screenplay](data/the-gift-of-the-magi/outputs/script.md)

**Credits.** Editorial references include Miller, [ZenStory](https://github.com/zenstory-ai/drama-skills), [Emma](https://github.com/adoria111/emma-screenwriting-skills) and [Shuohao](https://github.com/eternityspring/shuohao-skills).
