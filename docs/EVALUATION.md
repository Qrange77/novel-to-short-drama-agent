# Evaluation

The evaluation asks whether the writer and critic can locate a defect, request a specific repair, and preserve unaffected scenes. Source fidelity, revision compliance and dramatic judgment have different evidence.

| Check | Comparison | Observed result |
|---|---|---|
| Source fidelity | Three successive Magi versions checked against six annotated passages and reveal anchors | 6/6, 5/6, 6/6. The middle draft moved the price but omitted the original sale passage. The last revision supplied it. |
| Revision compliance | Show the hair-sale proceeds in episode two through two ten-dollar bills; then deliberately disclose the same amount in episode one | The approved visual reveal passes. The early disclosure is located at E01-S03 and approval is blocked. The final export scores 7/7 across six source anchors and one timed request. |
| Prop continuity | Della holds her hat against her chest, then is told to take it off | The critic traces the incompatible states to beats 1 and 3 of E01-S03. The writer replaces the affected scene. A new trace finds that the hat is on her head at both beats. |
| Transfer to another story | In *The Last Ferry*, Mira tears her ticket, then presents it intact | The packet/step run returned the two quoted beats. The writer changed the gate scene so the stamp spans two torn halves. The critic rechecked and approved. [Screenplay](../data/examples/ferry/script.md) · [Review trace](../data/examples/ferry/review.json) |
| Dialogue | Cut an unnecessary repetition of a locker number; keep Mira's deliberate request to inspect a stamp | The locker test returns a line-specific repair. The ferry review records the listener, dramatic intention and what the scene loses if the request is cut. |
| Pacing | Map Della's decision against her episode budget; supply an invalid choice beat in a separate test | The English example allocates 12 seconds to the table, 17 to the mirror and 31 to the sale. The planned turning point lands on “Please cut it.” A missing planned beat blocks approval. |

## Reproduce the results

Run the demo, evaluation and test commands in the [README](../README.md). Use the version API to compare the first, second and third Magi versions. To evaluate another story, export its season and supply a gold JSON file using the same format as `data/examples/magi-gold.json`:

```sh
python -m novel_to_drama eval output/my-story/season.json --gold my-gold.json
```

Each gold case specifies a name, acceptable source passage IDs, an optional first episode (use JSON null for unrestricted timing), and either surface forms or a regular expression. With a versioned season export, revision rules are checked alongside the gold cases. An unrelated story does not receive a Magi score.

The Magi run is a deterministic, authored regression scenario. The ferry run used the chat packet/step interface and a deliberately introduced continuity fault. The primary interface accepts pasted text and returns an approved screenplay in one HTTP request. Integration tests exercise the review loop and the model-service protocol using controlled model responses. A credentialed Vertex AI run is required to measure live generation quality. These checks establish workflow behavior. Estimating defect-detection rates or audience preferences requires fresh, blinded scripts and independent reviewers.

## Video-prompt export

The offline Magi example directs all 60 seconds of episode one. Tests render its 13 shots for
the generic and H3 targets, verify the haircut decision carries the approved line and scissor cue,
and check the post-cut reference state. Fault-injection cases cover unknown references, conflicting
looks, altered speech, insufficient voice time, an incorrect scene duration and a premature visual price.
A second test publishes *The Last Ferry* through the normal project/run API, uses controlled director
and critic responses, interrupts the second scene and resumes it. It compares the CLI files to the
HTTP response and checks that a repeat request reuses the saved scenes. These are text-pipeline tests.
The Magi reference is manually directed. Neither example measures generated video quality.
