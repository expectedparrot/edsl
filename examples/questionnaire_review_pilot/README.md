# Questionnaire review pilot

Four fresh, offline Codex sessions reviewed two six-item questionnaires. Each instrument contained an endorsement, overlapping response bins, a double-barrelled question and three designated sound items. One session per instrument used the CLI and bundled skills from main at `392db6c8a`. The other used the questionnaire review prototype. Both received the same prompt, source survey and requested output format.

| Across both instruments | Current harness | Prototype |
| --- | ---: | ---: |
| Seeded flaws identified | 6/6 | 6/6 |
| Sound items flagged | 3/6 | 1/6 |
| Items whose saved rewrite changed the intended measure | 2 | 0 |
| Recorded shell tool calls across both sessions | 48 | 33 |

For the library help desk, the control rewrite dropped accuracy from a question covering speed and accuracy. The prototype flagged the double-barrelled item and left it for the researcher to decide how to split it. It accepted the other two fixes in one command. On the repair questionnaire, both candidate runs flagged an item designated as sound about weekday versus weekend completion.

Two independent Codex grading sessions saw the original questions, planted flaws, candidate findings and revised questions under shuffled identifiers. They agreed on every count and affected item. The [pilot data](pilot.json) includes the candidate prompt, questions, findings, saved edits and assessments. Shell counts cover exploration and verification as well as editing. They depend on how an agent groups commands. This pilot used one run per condition and questionnaire, with model reviewers and an unpinned default Codex model. A preliminary run using Git-backed input packages encountered a sandbox Git configuration problem. The reported comparison used native survey JSON for both conditions.
