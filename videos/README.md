# Record the EDSL demos

The three GIFs in [gifs/](gifs/) follow the same coffee survey from design to data collection. Each one shows what a new user sees: they install EDSL once, open a coding agent in a folder and ask in plain words. The agent loads the `expectedparrot` skill and runs `ep` on its own. There is no project brief or `AGENTS.md`. The [plain-language prompts](prompts/) are the only script.

`agent-video` opens the agent in a real terminal, types one prompt per nonblank line and waits for each turn to finish. Then it saves an MP4 and a `.transcript.txt` of the screen. It records Claude Code by default. `--agent pi` records Pi.

## Set up once

From this `videos/` directory:

```sh
npm ci
uvx --from playwright==1.55.0 playwright install chromium
./agent-video setup-demo ~/edsl-demo --env-file ../.env
```

`setup-demo` creates a demo account in `~/edsl-demo` that holds only what the [installer](../harnesses/README.md) puts there. Your own plugins, MCP servers, skills and settings stay out of the recording. There is no browser step and no sign-in:

- **Keys.** From the env file it copies `EXPECTED_PARROT_API_KEY` into `~/edsl-demo/.env`, and `ANTHROPIC_API_KEY` into a private file that Claude Code reads through `apiKeyHelper`. Claude Code then bills that API key. Other keys are not copied, so `ep` uses Expected Parrot's hosted models.
- **EDSL.** It runs the installer from this checkout. Pass `--edsl main` or another requirement to install something else.
- **Claude Code.** It marks first-run setup and the study folder's trust question as done in the demo account's own config.

The demo account uses its own `CLAUDE_CONFIG_DIR`, `XDG_DATA_HOME` and `XDG_BIN_HOME`. HOME stays unchanged, because on macOS the system finds your login keychain through it. Rerun `setup-demo` after changing EDSL to update the demo's install.

## Record

Recordings default to `~/Movies/edsl-demos`. Use `-o` to choose a new filename for another take. Each clip starts a fresh session in the same study folder, so each GIF stands alone and the agent picks up the files from earlier clips.

With `--demo`, the agent runs in Claude Code's auto mode: a classifier approves safe commands, including the compound shell commands that allow rules cannot match, and the footer reads "auto mode on". The recorder also allows `ep`, `python3`, `python` and `jq` outright. It ignores MCP servers from `.mcp.json` files above the study folder, turns off claude.ai connectors, and hides prompt suggestions and spinner tips. If the agent still asks for permission, the recorder stops, names the flag to add (`--allow 'Bash(curl:*)'`, say) and keeps the transcript of the failed take. `--permission-mode` picks another mode. `--skip-permissions` removes every prompt, but then the footer reads "bypass permissions on".

### Build and edit the survey

```sh
./agent-video record prompts/build.txt --demo ~/edsl-demo --workdir ~/edsl-demo/study
./agent-video gif ~/Movies/edsl-demos/build.mp4
./agent-video compress ~/Movies/edsl-demos/build.gif
```

The third command writes `build-small.gif`. Use `--width`, `--fps` and `--colors` on either GIF command to tune file size and readability.

### Run the simulated interviews

Hosted inference uses Expected Parrot credits. [Model access and API keys](../docs/en/latest/api_keys.mdx)

```sh
./agent-video record prompts/personas.txt --demo ~/edsl-demo --workdir ~/edsl-demo/study --timeout 900
./agent-video gif ~/Movies/edsl-demos/personas.mp4
```

### Record a browser response and retrieve it

First record the agent creating the respondent link. The link is taken from that take's transcript. The browser script opens the link and submits **one live test response**: it answers Yes, chooses Espresso and types a morning drink. If your survey has different brew options, pass the exact label with `--brew`. Then record the agent retrieving the completed responses.

```sh
out="$HOME/Movies/edsl-demos"
./agent-video record prompts/share.txt --demo ~/edsl-demo --workdir ~/edsl-demo/study
url=$(grep -Eo 'https://[^[:space:]]+/respond/human-surveys/[0-9a-f-]{36}' "$out/share.transcript.txt" | head -1)
uv run --script record_coffee_response.py "$url" "$out/browser.webm"
./agent-video record prompts/results.txt --demo ~/edsl-demo --workdir ~/edsl-demo/study --resume "$(cat "$out/share.session")"
```

To join the terminal and browser clips, use FFmpeg and then convert the result to a GIF.

```sh
ffmpeg -n -i "$out/share.mp4" -i "$out/browser.webm" -i "$out/results.mp4" \
  -filter_complex '[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]' -map '[v]' \
  -r 24 -pix_fmt yuv420p "$out/human-responses.mp4"
./agent-video gif "$out/human-responses.mp4"
```

To start over, delete the files in `~/edsl-demo/study`. To publish a new take, copy the selected GIF into `gifs/` and update the matching section and alt text in the [repository README](../README.md).

`--continue` resumes the folder's most recent conversation instead of starting a fresh one. A failed take leaves its turns in that conversation, so fresh sessions are easier to redo.
