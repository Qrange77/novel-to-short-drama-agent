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

由于我没找到golden reference，

## Token cost

具体token cost和输入的短篇小说文本长度以及故事情节丰富度有很大的关系。
假设一个小说文本总共3000 tokens，

## Metrics

## Risks


