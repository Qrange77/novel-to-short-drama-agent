# Novel to Short Drama Agent

## User story

This project is designed for people who understand the model calling and production process of AICG, but lack a way with words and no background in screenwriting or directing.
As a novice short drama creator, I want to convert existing short story stories into scripts for film and television dramas, and then convert them into storyboards for filming, so that I can use the existing workflow for generating AICG videos to generate short dramas and upload them to streaming platforms (maybe as a side job).

## Design

This project consists of two agents, `Screenplay-Generator` and `Video-Prompt-Generator`. It mainly implements concepts such as Structured `Output`, `Guardrails`, `Generator/Critic Pattern`, etc.

For `Screenplay-Generator`, it requires inputting a PDF file or TXT text of a short story.
If you choose the continuous short story mode, which means not manually setting the script duration and number of episodes, the first sub agent: `Timing Editor` will be called. Its function is to read the original text, estimate the time required for actions, dialogues, and pauses based on the beginning, ending, and ending of the story plot, and finally sum them up to provide a reference for the duration of subsequent script writing.
Then, the second sub agent, `Writer`, began writing the novel text into the first version of the script. It will first arrange the key plot events and character selections for each episode, and then write specific script scenes based on them. Each episode's plot will be arranged with specific locations, actions, lines, and estimated duration, and references to the original text will be provided.
Next, it is necessary to verify the script. I used two paths here, one is local program validation (using Pydantic), and the other is calling the third sub agent: `Critic`. The design of local program verification is aimed at reducing token overhead on one hand, and strictly regulating the JSON format to standardize the format on the other hand. `Critic` will check for continuity of the story, correct dialogue, narrative rhythm, and other issues. If `Critic` returns acceptance, it will proceed to the next stage; If it needs to be corrected, it will be returned to the `Writer` with specific problem parts to regenerate, and then returned to `Critic`, repeating this process until it is accepted.

The input of the second agent `Video-Prompt-Generator` is a JSON file provided by `Screenplay-Generator`.
Firstly, it will call the first sub agent: `Art Director`. Its purpose is to organize events based on the script content, determine characters, shapes, and props.
Next, `Shot Director` will be called to start writing specific prompts for the video, designing specific storyboards, including scenes, camera positions, and actions. Afterwards, the local program (Pydantic) will still be used to verify the output format.
Then pass it on to `Shot Critic` to review and judge whether the shots are connected, whether the movements are captured clearly, whether the emotions are expressed reasonably, and provide acceptance results for each shot. If the acceptance is not passed, the `Shot Director` still needs to be reworked, and this process will continue until the acceptance is passed.

## Evaluation

Since I couldn't find a golden reference, I had to choose two evaluation methods: deterministic checks and rubric based LLM-as-a-review.
The deterministic checks section takes "The Gift of the Magi" as an example. The program scans the actions and lines of characters in the script, uses regularization to find the first matching scene, and finally checks whether the scene is correctly referenced in the original text.
The LLM-as-a-budget section involves reading the original novel and generating scripts, and evaluating compliance based on dimensions such as Source fidelity, Continuity, and Dramatization.

## Token cost

The specific token cost is closely related to the length of the input short story text and the richness of the story plot.
Assuming a novel text has a total of 3k tokens, and the entire plot is limited to three episodes with 30 storyboards per episode, including one local rewrite and review, the Screenplay Generator uses approximately 120k tokens in eight rounds of interaction.
The input accounts for a large part because the writer section needs to include the text input of each storyboard script, while the critic section not only needs to include the entire script, but also the original text for comparison.

## Metrics

I mainly pay attention to 3 directions:
First, the completion rate of scripts and storyboards, whether there are approved scripts, and whether there are complete video prompts with user-defined parameters.
Also generation latency, recording the time from users submitting the original novel text to receiving the script and storyboards separately.
Another thing worth adding is the First review revision rate, which may be the main reason for time consumption. Tracking it not only allows us to know the time consumption ratio, but also checks and improves the ability of the previous writer section.

## Risk

At first, I was worried about the abilities of the writer and critic: because video models cannot understand the expression of emotions, they can only display facial expressions and body movements. I am not sure if the writer can effectively transform these emotions into their manifestation; I'm also not sure if critic can recognize the discontinuity between shots.

In fact, both of these effects are better than I expected.
In "The Gift of Magi", in the video I generated, Magi's behaviors such as counting money and looking in the mirror effectively showcase her struggles, reluctance, and helplessness. The writer even added a scene of holding a coin and crying to increase her emotions. In 'The Last Ferry', I intentionally set contradictory shots, but Critic also effectively identified the lack of coherence in the shots and corrected it with my own ideas, making it reasonable and continuous.

Of course, the current agents have not been able to upload scripts to streaming platforms, which is also due to my incomplete video generation workflow.