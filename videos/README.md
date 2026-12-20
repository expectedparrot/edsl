# Record the EDSL demos

The three GIFs in [gifs/](gifs/) follow the same coffee survey from design to data collection. Each one shows what a new user sees: they install EDSL once, open a coding agent in an empty folder and ask in plain words. The agent loads the `expectedparrot` skill and runs `ep` on its own. There is no project brief or `AGENTS.md`. The [plain-language prompts](prompts/) are the only script.

`agent-video` opens the agent in a real terminal, types one prompt per nonblank line and waits for each turn to finish. Then it saves an MP4 and a `.transcript.txt` of the screen. It records Claude Code by default. `--agent pi` records Pi.

## Set up a demo account once

Record with a separate demo account that holds only what the [installer](../harnesses/README.md) puts there. Your own plugins, MCP servers, skills and settings then stay out of the recording. The account lives in one folder. It has its own Claude Code configuration (`CLAUDE_CONFIG_DIR`) and its own EDSL install (`XDG_DATA_HOME`, `XDG_BIN_HOME`). HOME stays unchanged, because on macOS Claude Code keeps its sign-in in your login keychain.

In this `videos/` directory, install the recorder's dependencies:

```sh
npm ci
uvx --from playwright==1.55.0 playwright install chromium
```

Install EDSL into the demo account. The installer opens a browser to sign the account in to Expected Parrot and saves the key in `$demo/.env`, which `ep` finds from the study folder. To record an unmerged branch, add `EDSL_REQUIREMENT=/path/to/edsl/checkout` after the `|`.

```sh
demo="$HOME/edsl-demo"
mkdir -p "$demo/study"
cd "$demo" && curl -fsSL https://raw.githubusercontent.com/expectedparrot/edsl/main/harnesses/install.sh |
  CLAUDE_CONFIG_DIR="$demo/claude" XDG_DATA_HOME="$demo/share" XDG_BIN_HOME="$demo/bin" bash -s -- claude-code
```

Then open Claude Code once as the demo account. Sign in, accept the folder trust question and type `/exit`.

```sh
cd "$demo/study" && CLAUDE_CONFIG_DIR="$demo/claude" claude
```

The variables apply only to those commands, so your own sessions keep your normal setup.

Go back to this `videos/` directory for the remaining commands, with `demo="$HOME/edsl-demo"` still set. `--demo "$demo"` gives the agent the same three variables, with `$demo/bin` first on PATH. Recordings default to `~/Movies/edsl-demos`. Use `-o` to choose a new filename for another take.

## Permissions

The recorder ignores the account's own Claude Code settings. It allows file edits and `ep` commands, including the absolute `ep` path the skill records. If the agent asks for anything else, the recorder stops, names the flag to add and keeps the transcript of the failed take. Add rules with `--allow 'Bash(python3:*)'`. With a demo account you can pass `--skip-permissions` instead.

## Build and edit the survey

```sh
./agent-video record prompts/build.txt --demo "$demo" --workdir "$demo/study"
./agent-video gif ~/Movies/edsl-demos/build.mp4
./agent-video compress ~/Movies/edsl-demos/build.gif
```

The third command writes `build-small.gif`. Use `--width`, `--fps` and `--colors` on either GIF command to tune file size and readability.

## Run the simulated interviews

`--continue` resumes the folder's last conversation, so the agent already knows the survey. Hosted inference needs Expected Parrot credits. [Model access and API keys](../docs/en/latest/api_keys.mdx)

```sh
./agent-video record prompts/personas.txt --demo "$demo" --workdir "$demo/study" --continue --timeout 900
./agent-video gif ~/Movies/edsl-demos/personas.mp4
```

## Record a browser response and retrieve it

First record the agent creating the respondent link. The link is taken from that take's transcript. The browser script opens the link and submits **one live test response**: it answers Yes, chooses Espresso and types a morning drink. If your survey has different brew options, pass the exact label with `--brew`. Then record the agent retrieving the completed responses.

```sh
out="$HOME/Movies/edsl-demos"
./agent-video record prompts/share.txt --demo "$demo" --workdir "$demo/study" --continue
url=$(grep -Eo 'https://[^[:space:]]+/respond/human-surveys/[0-9a-f-]+' "$out/share.transcript.txt" | tail -1)
uv run --script record_coffee_response.py "$url" "$out/browser.webm"
./agent-video record prompts/results.txt --demo "$demo" --workdir "$demo/study" --continue
```

To join the terminal and browser clips, use FFmpeg and then convert the result to a GIF. For a shorter README cut, trim idle time while models run. Hold the frames that show the skill loading, the respondent URL or the final results.

```sh
ffmpeg -n -i "$out/share.mp4" -i "$out/browser.webm" -i "$out/results.mp4" \
  -filter_complex '[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]' -map '[v]' \
  -r 24 -pix_fmt yuv420p "$out/human-responses.mp4"
./agent-video gif "$out/human-responses.mp4"
```

To start over, delete `$demo/study` and recreate it. Claude Code asks the trust question again for the new folder. To publish a new take, copy the selected GIF into `gifs/` and update the matching section and alt text in the [repository README](../README.md).
