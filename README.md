# <img src="static/edsl-wordmark.svg" alt="EDSL" width="180" height="48">

[![PyPI version](https://img.shields.io/pypi/v/edsl)](https://pypi.org/project/edsl/) [![MIT license](https://img.shields.io/badge/License-MIT-blue)](LICENSE) [![Y Combinator F25](https://img.shields.io/badge/Y%20Combinator-F25-ff6600)](https://www.ycombinator.com/companies/expected-parrot) [![Expected Parrot cache entry count](https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fwww.expectedparrot.com%2Fapi%2Fremote-cache%2Fpublic-stats&search=%22total_entries%22%5Cs%2A%3A%5Cs%2A%28%5Cd%7B1%2C3%7D%29%28%5Cd%7B3%7D%29%28%5Cd%7B3%7D%29%5Cb&replace=%241%2C%242%2C%243&label=EP+cache+entries&color=brightgreen)](https://www.expectedparrot.com/cache-stats)

<!-- The cache badge groups 7–9 digits until expectedparrot/coopr#4586 deploys /api/remote-cache/badge.json with server-side number formatting. -->

[Expected Parrot](https://www.expectedparrot.com/)’s EDSL is an MIT-licensed Python library for surveys and simulations. You describe a study in natural language, and your coding agent uses EDSL to write and run it. The study design lives in code, so you can inspect it, ask the agent to change it, and run it again.

E[🦜] [Full EDSL documentation](https://docs.expectedparrot.com/en/latest/index) · [Academic papers using or citing EDSL](https://docs.expectedparrot.com/en/latest/papers)

## The best way to use EDSL is with your coding agent

Run your agent’s install command once in a terminal. After that, every new session in any project can use EDSL: describe the study you want, for example “Make a three-question survey about coffee habits and show it here in the chat.” Your agent loads the `expectedparrot` skill when you ask about surveys, simulated respondents or labeling data, and that skill looks up the detailed guidance it needs.

[![Need help?](https://img.shields.io/badge/Need_help%3F-22863A?style=flat)](https://www.expectedparrot.com/respond/human-surveys/f10115dd-8503-4024-ab4d-9d32b14e30fa)

<details>
<summary><img src="docs/assets/harness-icons/codex.svg" width="22" height="22" alt=""> Codex</summary>

Run once in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- codex
```

This installs EDSL for your account, signs you in to Expected Parrot and adds the `expectedparrot` skill to Codex, installing Codex too if needed. Then start a new Codex session in any project. Add `--launch` to open Codex in the current folder when setup finishes. The experimental native question adapter requires the [separate launcher](edsl/harnesses/codex/README.md).

Prefer to set up from inside a Codex session? Paste:

```text
Set up EDSL for Codex: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- codex` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

New Codex sessions load the skill on their own.

</details>

<details>
<summary><img src="docs/assets/harness-icons/claude-code.svg" width="22" height="22" alt=""> Claude Code</summary>

Run once in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- claude-code
```

This installs EDSL for your account, signs you in to Expected Parrot and adds the `expectedparrot` skill to Claude Code, installing Claude Code too if needed. Then start a new Claude Code session in any project. Add `--launch` to open Claude Code in the current folder when setup finishes.

Prefer to set up from inside a Claude Code session? Paste:

```text
Set up EDSL for Claude Code: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- claude-code` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

New Claude Code sessions load the skill on their own.

</details>

<details>
<summary><img src="docs/assets/harness-icons/githubcopilot.svg" width="22" height="22" alt=""> GitHub Copilot CLI</summary>

Run once in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- copilot
```

This installs EDSL for your account, signs you in to Expected Parrot and adds the `expectedparrot` skill to GitHub Copilot CLI, installing GitHub Copilot CLI too if needed. Then start a new GitHub Copilot CLI session in any project. Add `--launch` to open GitHub Copilot CLI in the current folder when setup finishes.

Prefer to set up from inside a GitHub Copilot CLI session? Paste:

```text
Set up EDSL for GitHub Copilot CLI: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- copilot` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

New GitHub Copilot CLI sessions load the skill on their own.

</details>

<details>
<summary><img src="docs/assets/harness-icons/cursor.svg" width="22" height="22" alt=""> Cursor</summary>

Run once in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- cursor
```

This installs EDSL for your account, signs you in to Expected Parrot and adds the `expectedparrot` skill to Cursor, installing Cursor too if needed. Then start a new Cursor session in any project. Add `--launch` to open Cursor in the current folder when setup finishes.

Prefer to set up from inside a Cursor session? Paste:

```text
Set up EDSL for Cursor: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- cursor` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

New Cursor sessions load the skill on their own.

</details>

<details>
<summary>More agents: OpenCode, Pi, Google Antigravity CLI, Vercel fx, Meta Muse Code, Mistral Vibe</summary>

<details>
<summary><img src="docs/assets/harness-icons/opencode.svg" width="22" height="22" alt=""> OpenCode</summary>

Run once in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- opencode
```

This installs EDSL for your account, signs you in to Expected Parrot and adds the `expectedparrot` skill to OpenCode, installing OpenCode too if needed. Then start a new OpenCode session in any project. Add `--launch` to open OpenCode in the current folder when setup finishes.

Prefer to set up from inside a OpenCode session? Paste:

```text
Set up EDSL for OpenCode: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- opencode` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

New OpenCode sessions load the skill on their own.

</details>

<details>
<summary><img src="docs/assets/harness-icons/pi.svg" width="22" height="22" alt=""> Pi</summary>

Run once in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- pi
```

This installs EDSL for your account, signs you in to Expected Parrot and adds the `expectedparrot` skill to Pi, installing Pi too if needed. Then start a new Pi session in any project. Add `--launch` to open Pi in the current folder when setup finishes.

Prefer to set up from inside a Pi session? Paste:

```text
Set up EDSL for Pi: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- pi` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

New Pi sessions load the skill on their own.

</details>

<details>
<summary><img src="docs/assets/harness-icons/antigravity.png" width="22" height="22" alt=""> Google Antigravity CLI</summary>

Run once in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- antigravity
```

This installs EDSL for your account, signs you in to Expected Parrot and adds the `expectedparrot` skill to Google Antigravity CLI, installing Google Antigravity CLI too if needed. Then start a new Google Antigravity CLI session in any project. Add `--launch` to open Google Antigravity CLI in the current folder when setup finishes.

Prefer to set up from inside a Google Antigravity CLI session? Paste:

```text
Set up EDSL for Google Antigravity CLI: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- antigravity` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

New Google Antigravity CLI sessions load the skill on their own.

</details>

<details>
<summary><img src="docs/assets/harness-icons/vercel-fx.svg" width="22" height="22" alt=""> Vercel fx</summary>

Run once in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- fx
```

This installs EDSL for your account, signs you in to Expected Parrot and adds the `expectedparrot` skill to Vercel fx, installing Vercel fx too if needed. Then start a new Vercel fx session in any project. Add `--launch` to open Vercel fx in the current folder when setup finishes.

Prefer to set up from inside a Vercel fx session? Paste:

```text
Set up EDSL for Vercel fx: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- fx` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

New Vercel fx sessions load the skill on their own.

</details>

<details>
<summary><img src="docs/assets/harness-icons/meta.svg" width="22" height="22" alt=""> Meta Muse Code</summary>

Run once in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- muse
```

This installs EDSL for your account, signs you in to Expected Parrot and adds the `expectedparrot` skill to Meta Muse Code, installing Meta Muse Code too if needed. Then start a new Meta Muse Code session in any project. Add `--launch` to open Meta Muse Code in the current folder when setup finishes.

Prefer to set up from inside a Meta Muse Code session? Paste:

```text
Set up EDSL for Meta Muse Code: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- muse` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

New Meta Muse Code sessions load the skill on their own.

</details>

<details>
<summary><img src="docs/assets/harness-icons/mistralai.svg" width="22" height="22" alt=""> Mistral Vibe</summary>

Run once in a terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- vibe
```

This installs EDSL for your account, signs you in to Expected Parrot and adds the `expectedparrot` skill to Mistral Vibe, installing Mistral Vibe too if needed. Then start a new Mistral Vibe session in any project. Add `--launch` to open Mistral Vibe in the current folder when setup finishes.

Prefer to set up from inside a Mistral Vibe session? Paste:

```text
Set up EDSL for Mistral Vibe: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- vibe` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

New Mistral Vibe sessions load the skill on their own.

</details>

Amp, Kiro CLI and Cline: see the [harness setup guide](harnesses/README.md#amp-kiro-cli-and-cline).

</details>

The installer sets up EDSL once for use across your projects. [Setup options](harnesses/README.md#installing-the-agent-from-a-terminal)

## Answer Survey Questions Inside Your Agent

Experimental adapters let an agent administer a saved EDSL Survey using its
host's question controls. EDSL validates and saves your answers; the adapter
returns the receipt so the agent can continue with your input.

| Harness | Question interface | Setup and status |
| --- | --- | --- |
| Pi | Choice lists, checkboxes, multiline editor | Installer enables the extension; tested with 1.8.0 |
| OpenCode | Terminal dialogs and editor | Installer enables server and TUI plugins; tested with 1.19.6 |
| Claude Code | Native MCP forms | Installer enables the plugin; requires 2.1.328+, tested with 2.1.337 |
| Codex | Native MCP choices, text, and True/False fields for checkbox options | [Separate launcher](edsl/harnesses/codex/README.md); tested with 0.169.0 |
| Antigravity CLI | Prototype only | **Not ready:** external MCP forms cancel before display in 1.5.25; [findings and reproduction](edsl/harnesses/antigravity/README.md) |

Pi, OpenCode, and Claude Code collect answers when the agent invokes `ep ask`.
Codex uses explicit `ask_user_survey` and `resume_user_survey` tools. Answers
advance directly in Codex, with one final review; Escape opens navigation
options. These integrations have been tested in local terminals. Other harnesses
listed above have CLI and skill setup, but no verified question adapter yet.

See [adapter setup and controls](harnesses/README.md#native-user-question-adapters)
and the [host-neutral request/response contract](harnesses/user-input.md).
To try the adapters before this branch is merged, use the
[checkout installation instructions](harnesses/README.md#trying-the-adapters-from-a-checkout).

## Build and Edit Surveys

Ask your coding agent to make a coffee survey, then tell it to skip the brew question for people who don’t drink coffee. The updated questionnaire shows exactly where a “No” answer leads.

![Pi builds a three-question coffee survey and previews the skip rule beside the No answer and the brew question.](videos/gifs/build-and-edit.gif)

## Run with LLM-Simulated Personas

One Expected Parrot E[🦜] API key gives you access to models from OpenAI, Anthropic, and Google through hosted inference. Here, each model answers the same survey as a night-shift nurse, a barista, and a tea drinker. Compare all nine interviews in one results table.

![Pi creates three fictional personas and compares their coffee survey answers across three model providers.](videos/gifs/simulated-personas.gif)

## Collect Responses from Real People

Send the same survey to people by link or email invitation. This demo follows one test response from the browser form to the answers saved in EDSL Results.

![Pi creates a respondent link, a browser submits the coffee survey, and Pi retrieves the three answers.](videos/gifs/human-responses.gif)

## Key features

| What you want to do | What EDSL lets you do |
| --- | --- |
| Design a questionnaire | Mix rankings, matrices, budget allocations, scales, and open text. Branch on an answer, quote it in a later question, or ask a follow-up about each item someone lists. [Question catalog](https://docs.expectedparrot.com/en/latest/questions) · [Survey logic](https://docs.expectedparrot.com/en/latest/guides/survey_logic) |
| Run a controlled experiment | Cross two versions of a message with the same personas and models. Compare ratings by wording, respondent profile, and model while holding the other inputs fixed. [Experimental conditions](https://docs.expectedparrot.com/en/latest/guides/experimental_conditions) |
| Compare AI models | Ask hundreds of models the same questions with one Expected Parrot key, use your own provider keys, or connect a local model server. Compare which records the models disagree on. [Model access](https://docs.expectedparrot.com/en/latest/api_keys) · [Model comparisons](https://docs.expectedparrot.com/en/latest/guides/model_comparisons) |
| Field the same study with people | Send a URL or email invitations, or recruit through Prolific with eligibility filters and a cost estimate. Retrieve responses for analysis alongside the simulations. [Human studies](https://docs.expectedparrot.com/en/latest/guides/human_studies) · [Prolific](https://docs.expectedparrot.com/en/latest/prolific) |
| Conduct qualitative interviews | Put an AI-led interview next to a rating question. Have the interviewer probe the reason for the rating and retain the conversation transcript with the structured answers. [Interview guide](https://docs.expectedparrot.com/en/latest/guides/human_interviews) |
| Label data and check agreement | Apply a codebook to documents, images, or spreadsheet rows. Give people the same labeling task, match answers by record ID, and inspect where people and models disagree. [Data labeling](https://docs.expectedparrot.com/en/latest/guides/data_labeling) · [Human validation](https://docs.expectedparrot.com/en/latest/research/human_validation) |
| Trace and analyze answers | Inspect the prompt, model, persona, and scenario behind an answer. Query results with SQL, take selected columns into pandas, or export a CSV. [Results guide](https://docs.expectedparrot.com/en/latest/results) |
| Rerun and share a study | Reuse cached model responses, save the survey and its inputs as a job, and share it so a collaborator can rerun the same design. [Caching](https://docs.expectedparrot.com/en/latest/cache) · [Saving and sharing](https://docs.expectedparrot.com/en/latest/guides/saving_objects) |

<details>
<summary>More study designs and tools</summary>

| What you want to do | What EDSL lets you do |
| --- | --- |
| Test for order effects | In simulated interviews, shuffle choices while keeping “Other” last, reverse a rating scale, or draw questions from a pool. The results record what each interview received. [Randomization guide](https://docs.expectedparrot.com/en/latest/surveys) |
| Pilot an instrument | Ask models to flag ambiguous wording before fielding a survey, or try two labeling instructions on identical records and see which answers change. [Survey pretesting](https://docs.expectedparrot.com/en/latest/research/pretesting) · [Prompt sensitivity](https://docs.expectedparrot.com/en/latest/research/prompt_sensitivity) |
| Elicit population forecasts | Turn a questionnaire into a meta-survey. Describe a population and ask models to predict the share that would choose each option, then compare those forecasts with observed responses. [Meta-surveys](https://docs.expectedparrot.com/en/latest/meta_surveys) |
| Score many items against a rubric | Batch choice and rating questions about the same material with a supported judgment model. Inspect the probability it assigned to each option alongside its selected answer. [Evaluations](https://docs.expectedparrot.com/en/latest/evaluations) |
| Study how models use tools | Give a supported model web search in a direct provider run. Inspect the search events and citations returned by the provider alongside the answer. [Provider tools](https://docs.expectedparrot.com/en/latest/language_models#provider-tools) |
| Manage larger runs | Estimate cost before launching, submit a background job, close the notebook, and retrieve the results when it finishes. [Costs](https://docs.expectedparrot.com/en/latest/costs) · [Background jobs](https://docs.expectedparrot.com/en/latest/guides/background_jobs) |
| Coordinate participants across stages *(experimental)* | Have several participants propose ideas independently, then give a reviewer their proposals to choose from. Assign steps to people, models, or scripted respondents. [Respondent workflows](https://docs.expectedparrot.com/en/latest/workflows) |
| Simulate markets or enforce quotas *(experimental)* | Let interviews read and update shared state. Reserve the last place in a survey group or collect bids and determine who wins a second-price auction. [Survey quotas](https://docs.expectedparrot.com/en/latest/shared-state/survey-quotas) · [Auction example](https://docs.expectedparrot.com/en/latest/shared-state/second-price-auction) |

</details>

For Python setup and a worked example, see the [installation guide](https://docs.expectedparrot.com/en/latest/installation) and [first survey tutorial](https://docs.expectedparrot.com/en/latest/starter_tutorial).
