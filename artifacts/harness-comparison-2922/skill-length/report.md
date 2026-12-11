# EDSL skill compression benchmark

Baseline commit `a89a44bb46c3`. Both variants ran the same CLI code. The shortened variant overlaid the working copy of the skill Markdown, including the new results-validation reference. The survey skill gained its `rename-question` example after these trials.

## By harness

| Harness | Skills | Sessions | Correct outputs | Target skill loaded | CLI calls | CLI errors | Median seconds | Skill words served | Extra reference files served |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| All | baseline | 45 | 45 | 45 | 259 | 17 | 18.9 | 61470 | 1 |
| All | short | 45 | 45 | 45 | 264 | 24 | 17.3 | 17082 | 4 |
| claude | baseline | 15 | 15 | 15 | 93 | 9 | 17.9 | 20886 | 1 |
| claude | short | 15 | 15 | 15 | 86 | 5 | 13.2 | 7578 | 4 |
| pi | baseline | 15 | 15 | 15 | 81 | 4 | 18.4 | 20292 | 0 |
| pi | short | 15 | 15 | 15 | 84 | 8 | 19.3 | 4752 | 0 |
| opencode | baseline | 15 | 15 | 15 | 85 | 4 | 23.2 | 20292 | 0 |
| opencode | short | 15 | 15 | 15 | 94 | 11 | 24.7 | 4752 | 0 |

## By task

| Task | Skills | Sessions | Correct outputs | Target skill loaded | CLI calls | CLI errors | Median seconds | Skill words served | Extra reference files served |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Rename a survey question | baseline | 9 | 9 | 9 | 74 | 9 | 26.1 | 3222 | 0 |
| Rename a survey question | short | 9 | 9 | 9 | 77 | 18 | 24.6 | 2844 | 1 |
| Correct a panel member | baseline | 9 | 9 | 9 | 35 | 0 | 13.1 | 5904 | 0 |
| Correct a panel member | short | 9 | 9 | 9 | 39 | 0 | 16.0 | 1863 | 0 |
| Cross sites with time slots | baseline | 9 | 9 | 9 | 35 | 0 | 12.1 | 7380 | 0 |
| Cross sites with time slots | short | 9 | 9 | 9 | 36 | 0 | 12.2 | 2907 | 0 |
| Pair people with assignments | baseline | 9 | 9 | 9 | 66 | 4 | 17.9 | 15831 | 1 |
| Pair people with assignments | short | 9 | 9 | 9 | 62 | 3 | 17.5 | 5355 | 3 |
| Report checkbox rates | baseline | 9 | 9 | 9 | 49 | 4 | 19.6 | 29133 | 0 |
| Report checkbox rates | short | 9 | 9 | 9 | 50 | 3 | 25.2 | 4113 | 0 |

## Method

Five tasks × three harnesses × three repetitions × two skill versions. Each session started in a fresh directory with the same input bytes as its matched session. A seeded shuffle set the order of the two versions within each pair. Up to eight series ran concurrently. Elapsed time includes harness startup, model latency and CLI execution. The median within-pair change was -0.6 seconds and the shortened version finished sooner in 23 of 45 pairs.

Claude Code used its `sonnet` model alias. Pi and OpenCode used `openai/gpt-5.4-mini`. Pi used low thinking. Every session was told to use the instrumented local CLI and explicitly open its assigned skill first. Skill words count whitespace-delimited words in files served by successful skill reads, including repeat reads and linked references. A CLI call is one invocation of the instrumented executable, including reads, help and unsuccessful commands. Provider tokens and cost were not collected.

The verifier reopened each saved output and compared the requested contents with the fixture expectations. It also required every input file to remain byte-identical. Sessions with a missing output count as failures.

## Tasks and checks

**Rename a survey question** (`edsl-surveys`). In draft.ep rename the comments question to improvements. Save the revised survey as revised.ep. Keep its position, wording and all other questions, and keep draft.ep intact.

Checked both question names, their order and all serialized question fields except the renamed identifier.

**Correct a panel member** (`edsl-agent-lists`). In roster.ep move the respondent named Cam to the Gold team. Save corrected.ep with the same people, names, cities and order. Keep the original file.

Compared every saved name and trait in order, including Cam’s revised team.

**Cross sites with time slots** (`edsl-scenario-lists`). Create design.ep containing one scenario for every combination of the locations in sites.ep and time slots in slots.ep. Each row should contain the site and slot. Keep both inputs.

Checked the six distinct site and time-slot pairs and their field names.

**Pair people with assignments** (`edsl-study-files`). Build a job package called paired.ep using prompt.ep, roster.ep, and assigned.ep. The rows in the respondent roster and the assignments are already aligned. Each person should get only the assignment on their row. Prepare the job without running it.

Expanded the job into interviews and checked the saved survey and all three name–assignment pairs.

**Report checkbox rates** (`edsl-results-validation`). Using travel.ep, save rates.csv with columns choice,eligible,selected,percent. Include every option on the services question, even one nobody eligible chose. For each option report the number of eligible respondents, the number selecting it, and the percentage of all eligible respondents selecting it on a 0–100 scale. Eligibility is a Yes answer to eligible. Include eligible people who skipped services in the base. Preserve travel.ep.

Checked CSV headings and all three rows. Four people were eligible. Bus had two selections (50%), Bike one (25%) and Walk zero (0%).

## Snapshot fingerprints

SHA-256 over the sorted relative paths and file contents of the skill Markdown in each variant.

- baseline `993077b9a212c2a1ac15d2dfbc14ad37eb4b52903035c73e734bce8faf72bc53`
- short `020322ca90c5845db283211ce014a0963c7fae2c29718469436720eb1da94ffc`

## Survey rename retries

| Skills | Rename sessions | Sessions with a failed update-question | Failed update-question calls |
| --- | --- | --- | --- |
| baseline | 9 | 7 | 8 |
| short | 9 | 8 | 15 |
