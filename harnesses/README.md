# EDSL agent setup by harness

EDSL ships task-specific, version-matched skills with the Python package. A
harness does not need a second copy of every EDSL skill. The installer adds
only the small `expectedparrot` skill to your agent's user skills, so it is
available in every session. Its description makes the agent load it for surveys,
simulated respondents, data labeling and related research tasks; it then
searches and loads only the EDSL guidance that matches the current task, using
the installed package's `ep` CLI.

See the [Harbor survey-authoring benchmark](vignettes/README.md) for researcher requests, saved-object checks and the current baseline.

For host-rendered clarification surveys, see the [user-input adapter
contract](user-input.md). It documents `ep ask` and the `ep user-input`
commands for reading requests and submitting actual user responses. The Pi,
OpenCode, and Claude Code installers enable terminal adapters; installing skills alone does not.

## Native user-question adapters

CLI and skill installation does not imply native question UI support.
Prefer each host's own question controls; EDSL owns survey validation and
saved responses. The experimental adapters currently cover:

| Host | Native interface | Integration |
| --- | --- | --- |
| Pi (tested with 1.8.0) | Choice lists, checkboxes, multiline editor | Extension intercepts `ep ask` |
| OpenCode (tested with 1.19.6) | Native terminal dialogs | Server and TUI plugins |
| Claude Code (tested with 2.1.337; requires 2.1.328+) | Native MCP forms | Hooks collect after `ep ask` |
| Codex (tested with 0.169.0) | Native MCP choices, text and boolean fields | Explicit survey/resume tools; [local launcher](../edsl/harnesses/codex/README.md) |
| Antigravity CLI | Built-in native questions verified; external MCP forms cancel before display in 1.5.25 | [Prototype and reproduction](../edsl/harnesses/antigravity/README.md); **not ready for use** |

Codex's local launcher is currently separate from `install.sh`. It uses native
True/False fields for checkbox options because the terminal renderer does not
yet render multi-select arrays. Other listed harnesses have CLI/skill setup;
their native question integrations still need capability and lifecycle tests.
Codex advances on each answer without another confirmation, then shows one
final review. Escape opens optional navigation actions.

## Trying the adapters from a checkout

The standard installer uses EDSL from `main`. While this PR is pending, check
out `harness-improvements` and explicitly install that checkout so the CLI and
adapter code match:

```bash
git clone --branch harness-improvements https://github.com/expectedparrot/edsl.git edsl-harness-improvements
cd edsl-harness-improvements
EDSL_REQUIREMENT="$PWD" bash harnesses/install.sh pi --launch
```

Replace `pi` with `opencode` or `claude-code` for those adapters. The installer
uses a managed EDSL environment and registers the selected adapter. Omit
`--launch` to finish setup without opening the agent. Rerun the same command
after updating the checkout, then start a fresh session.

For Codex, follow the [separate launcher instructions](../edsl/harnesses/codex/README.md)
with an `ep` from this checkout and Python with the optional MCP dependency.
Installing the Codex skills alone does not enable question forms. Antigravity's
standard installer likewise installs only CLI/skills; its blocked prototype is
not enabled automatically.

## Small model panels and simple reports

Use filters and a bounded sample instead of loading the entire model catalog:

```bash
ep models --text --sample 10 --seed 42
```

Sampling is without replacement from the filtered catalog; the seed reproduces
the selection when that catalog is unchanged. `--sort` controls display order
without changing the sample. `--sample` and `--limit` are mutually exclusive;
requesting more models than match the filters returns a usage error. Save the
selected service/model pairs in a ModelList for durable reuse.

For a simple descriptive report, inspect the saved Results and summarize the
requested information directly. Research discovery is for tasks that need a
research method; a suggested playbook does not require adding a coding study.
After `ep run --background --wait`, the outer `data.meta.result_count` matches
the retrieved results count in `data.meta.remote_job.wait.result_count`.

## When someone pastes the README prompt into a running agent

Run the installer command from the prompt as given, without `--launch`, since the session is already running. It installs EDSL or updates an existing installation, so it is safe to run either way. If it starts `ep auth login`, let the user complete the browser sign-in.

Then use the shared executable, `"${XDG_DATA_HOME:-$HOME/.local/share}/edsl/harness-venv/bin/ep"`, for the rest of the session unless `ep` on PATH is the same file. Run `ep skills show expectedparrot` and follow its guidance. The harness discovers the newly installed skill only in new sessions.

When setup succeeds, tell the user EDSL is ready and that new sessions will load the `expectedparrot` skill on their own. If they included a research task, continue with that task.

## Installing the agent from a terminal

Run the installer once for your agent. By default, the installer manages one copy of EDSL for your account and installs the `expectedparrot` skill for all projects. The installed skill records the path of that copy's `ep`, for agents whose shell does not have `~/.local/bin` on PATH. It creates a launcher at `~/.local/bin/ep` (or `$XDG_BIN_HOME/ep`) if that name is free. For Claude Code it honors `CLAUDE_CONFIG_DIR`, installing the skill in that directory's `skills` folder. Include `~/.local/bin` on your shell’s PATH to run `ep` from any folder. Rerun the installer to update the shared copy.

Use `--setup` if you want to choose the installation scope explicitly.

| Choice | What the agent discovers | Where EDSL lives |
| --- | --- | --- |
| `--setup user` (default) | A copy of the single skill `expectedparrot` in the harness's user skill directory; it looks up other guidance with `ep` | `$XDG_DATA_HOME/edsl/harness-venv`, defaulting to `~/.local/share/edsl/harness-venv` |
| `--setup full` | All bundled skills, linked in the harness's user skill directory | The same shared environment |
| `--setup project` | All bundled skills, linked in this project's harness skill directory | `.edsl-venv` in this project |

`--setup router` is accepted as an earlier name for `--setup user`. The default setup removes links that an earlier full install of the same EDSL environment left in the user skill directory, and an earlier `edsl-harness` copy or link, so the agent sees one EDSL skill.

For example, `bash harnesses/install.sh antigravity --setup project --launch` sets up the current project and opens Antigravity. It supports macOS, Linux, and WSL.

Linked skills (`full` and `project`) track updates in their chosen environment. Rerun the same installer command after an upgrade to pick up new or retired skills, then start a fresh agent session. The installer replaces links to EDSL skills in another environment, and lists where they pointed under `removed_links`. If a destination holds anything else it cannot update, such as a copy where it would add a link, the installer identifies the conflict. Move the conflicting entries outside the discovery directory before retrying. Older user-level copies may also appear alongside project skills.

The installer installs or updates EDSL from GitHub (`main` by default, or
`EDSL_REQUIREMENT` when supplied). EDSL needs Python 3.10–3.13. Without `uv` or a
supported Python, the installer downloads a private copy of `uv` to
`~/.local/share/edsl/uv`, which fetches Python 3.12. It installs
`edsl[agent]`, which covers printing and scanning, QR codes, spreadsheet and Word
exports, charts, local survey review and browser screenshots. It also downloads
the small headless browser that Playwright uses, and continues without it if that
fails. Provider SDKs, notebook tools and other extras stay optional: the error for a missing package gives the command that
adds it to that environment. A custom `EDSL_REQUIREMENT` is used as given, so
include `[agent]` in it for the same features. `pip install edsl` still installs
only the base package. The installer runs `ep auth status` and, if
`data.authenticated` is false, starts `ep auth login`. Complete the Expected
Parrot sign-in in your browser. The key is saved for your user account, so it
works in every directory. A key in a project's `.env` or in
`EXPECTED_PARROT_API_KEY` takes precedence. For an existing installation, run
`ep auth status`, use `ep auth login` if needed, and check the status again
before reporting that cloud access is ready. Never print API keys. This is
separate from model-provider credentials: direct inference with a provider
requires that provider's key, while Expected Parrot account access can be used
for available models. See [Managing Keys](https://docs.expectedparrot.com/en/latest/api_keys)
for credential setup. The installer does not configure model-provider keys.

The Pi installer also registers a survey preview tool. Ask Pi to “show me the updated survey” after an edit. Pi passes the saved survey to EDSL and renders the resulting Markdown in the conversation. The preview completes that turn. For a long survey you can ask for a page, for example “show me the first five questions.” If Pi is already running when you install the extension, use `/reload` to load it.

With Pi 1.8 or newer, the installer also enables user survey questions in the
terminal. When the agent invokes `ep ask`, Pi shows the frozen questionnaire,
waits for your input, saves the validated response through EDSL and resumes the
agent. Single-choice lists use arrow keys and Enter; checkboxes use Space to
toggle and Enter to confirm. Free text opens a multiline editor. Review the
answers before submitting. Ctrl+S skips a choice question, Ctrl+X requests
cancellation, and Escape pauses without submitting.

To try a saved Survey without a model call, run `/edsl-ask path/to/brief.ep`
inside Pi. It creates a uniquely named answer JSON file in the current project.
Use `/edsl-respond` to resume a paused survey or retry saving a response after
an error. These manual commands display the completion in the conversation;
send your next message when you want the model to continue. A survey initiated
by the agent resumes its active turn automatically after successful submission.

The adapter restores pending work when you resume the same Pi session. Its
private state lives beneath Pi's agent directory in `edsl-user-input/`, with a
separate mailbox for each session and workspace. It activates only in terminal
mode and leaves an already configured `EP_USER_INPUT_DIR` to its existing host.
It does not select a model or configure credentials. See the [adapter test
instructions](user-input.md#testing-the-pi-adapter) for the local model stub test.

OpenCode's local terminal adapter (tested with 1.19.6) offers the same survey
protocol through native dialogs. Run `/edsl-ask` and enter the saved Survey's
path, or ask the agent to call `ep ask`. Use arrows and Enter to select an
answer. For checkboxes, Enter toggles each choice; select **Confirm selections**
when finished. Free text opens an editor. Skip, cancel, and pause are explicit
menu actions; Escape pauses. `/edsl-respond` resumes completed question drafts
in the same session. After a manual response, send a message to continue the
agent; an active agent turn continues automatically after submission.

The OpenCode installer registers both server and TUI plugins using
`opencode plugin`. This adapter requires both processes to share the local
filesystem; remote attach, web, and headless clients are not supported.
It does not change the selected model or credentials. State is stored under
`$XDG_STATE_HOME/edsl/opencode` (default `~/.local/state/edsl/opencode`).
See [OpenCode testing and lifecycle](user-input.md#opencode-terminal-lifecycle).

To install this experimental OpenCode adapter from the current checkout:

```bash
EDSL_REQUIREMENT="$PWD" bash harnesses/install.sh opencode --launch
```

To install and launch Pi from a local checkout:

```bash
EDSL_REQUIREMENT="$PWD" bash harnesses/install.sh pi --launch
```

Claude Code uses native MCP forms, with a hook that waits after `ep ask` and
adds the validated receipt before the model continues. Requires Claude Code
2.1.328+ (tested with 2.1.337); older versions lack the required hook failure
controls. The installer adds the Python MCP SDK and registers an `edsl-local`
marketplace containing the generated plugin, bound to the selected EDSL CLI.

```bash
EDSL_REQUIREMENT="$PWD" bash harnesses/install.sh claude-code --launch
```

Inside Claude, use `/edsl-user-input:ask path/to/survey.ep`, or ask it to
administer a saved Survey. These commands use a model call to invoke the CLI.
Right expands a choice field; Space selects or toggles an option; Enter moves
to the next field. Select Accept to submit the question. The Navigation field
provides skip, cancel, and pause. Escape or Decline pauses the turn. Send another
message or use `/edsl-user-input:respond` to resume; pending forms are collected
before that message reaches the model. Resume the same session after a restart.
See the [Claude adapter documentation](../edsl/harnesses/claude_code/README.md)
for standalone plugin setup and recovery details. This adapter is verified for
the local terminal; it does not configure a model or credentials.

Replace `pi` with a name from the table below. To run the script without
cloning EDSL:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- pi --launch
```

User skill directories are listed below. Harness conventions can change; check the
linked setup guide if the target does not discover the skill.

| Harness | Script name | Suggested skill directory | Setup guide |
| --- | --- | --- | --- |
| Codex | `codex` | `~/.agents/skills` | [EP Agent Codex guide](https://github.com/expectedparrot/ep-ra/tree/main/harnesses/codex) |
| Claude Code | `claude-code` | `~/.claude/skills` | [EP Agent Claude Code guide](https://github.com/expectedparrot/ep-ra/tree/main/harnesses/claude-code) |
| OpenCode | `opencode` | `~/.config/opencode/skills` | [EP Agent OpenCode guide](https://github.com/expectedparrot/ep-ra/tree/main/harnesses/opencode) |
| Pi | `pi` | `~/.pi/agent/skills` | [EP Agent Pi guide](https://github.com/expectedparrot/ep-ra/tree/main/harnesses/pi) |
| Antigravity CLI | `antigravity` | `~/.gemini/config/skills` | [EP Agent Antigravity guide](https://github.com/expectedparrot/ep-ra/tree/main/harnesses/antigravity) |
| Vercel fx | `fx` | `~/.fx/skills` | [EP Agent fx guide](https://github.com/expectedparrot/ep-ra/tree/main/harnesses/fx) |
| Meta Muse Code | `muse` | `~/.agents/skills` | [Muse Code](https://dev.meta.ai/products/muse-code) · [Skill discovery](https://dev.meta.ai/docs/muse-code/extending) |
| Mistral Vibe | `vibe` | `~/.agents/skills` | [Vibe setup](https://docs.mistral.ai/vibe/code/cli) · [Skill discovery](https://docs.mistral.ai/vibe/code/cli/skills) |
| GitHub Copilot CLI | `copilot` | `~/.agents/skills` | [Copilot CLI skills](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills) |
| Cursor | `cursor` | `~/.cursor/skills` | [Cursor skills](https://cursor.com/docs/skills) |
| Amp | `amp` | `~/.agents/skills` | [Amp skills](https://ampcode.com/docs/customize/skills) |
| Kiro CLI | `kiro` | `~/.kiro/skills` | [Kiro skills](https://kiro.dev/docs/cli/skills/) |
| Cline | `cline` | `~/.cline/skills` | [Cline skills](https://docs.cline.bot/customization/skills) |

Muse Code and Vibe also discover project skills in `.agents/skills` after you trust the project directory.

If the harness accepts project instructions, add a short pointer such as:

> For EDSL tasks, use the `expectedparrot` skill. It routes you to the installed
> EDSL version's relevant skills and package guidance.

With the default setup, rerun the installer to refresh the `expectedparrot` skill after an upgrade. With fx, a linked skill outside its trusted directories may require configuring a skill symlink authority. See the [fx troubleshooting guide](https://fx.sh/docs/using-fx/troubleshooting).

## Amp, Kiro CLI, and Cline

### Amp

Paste into Amp:

```text
Set up EDSL for Amp: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- amp` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

To install and launch from your terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- amp --launch
```

### Kiro CLI

Paste into Kiro CLI:

```text
Set up EDSL for Kiro CLI: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- kiro` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

To install and launch from your terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- kiro --launch
```

### Cline

Paste into Cline:

```text
Set up EDSL for Cline: run `curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- cline` and let me complete the Expected Parrot sign-in in my browser if it asks. Then run `ep skills show expectedparrot` with the installed `ep` (`~/.local/share/edsl/harness-venv/bin/ep` if `ep` is not on PATH) and follow its guidance. Details: https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/README.md
```

To install and launch from your terminal, with npm installed:

```bash
curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh | bash -s -- cline --launch
```

## Project layout

The `expectedparrot` skill gives a conservative starting layout for new EDSL work
and points to the more specific `edsl-study-files` skill. For a larger research
workflow, use the relevant package's scaffold and conventions instead. Start
by inspecting the workspace and preserve its existing organization.

## Research discovery

Run `ep search "<research question or method>"`. Each result identifies a skill,
package, playbook, or saved object and gives a `next_command`. The default
playbook collection is `johnjhorton/research-agent`. Inspect or replace your
collections and individual playbooks with `ep search-sources --help`.

## Testing the published installers

From the repository root, run `python3 harnesses/tests/smoke_readme.py codex pi`
with Docker running. Use `--all` to test every harness. Each case runs the
published README command as a new Linux user in its own disposable container,
checks the skill and launcher, and creates and reopens a local survey. The test
uses a placeholder Expected Parrot key and a loopback URL. Browser login,
interactive launch, and agent conversations require separate tests.
