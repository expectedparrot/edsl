# /// script
# requires-python = ">=3.10"
# dependencies = ["playwright==1.55.0", "pexpect==4.9.0", "imageio-ffmpeg>=0.6,<1", "python-dotenv>=1,<2"]
# ///
"""Record scripted conversations in a real coding-agent terminal and process them locally."""

import argparse
import asyncio
import codecs
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MOVIES = Path.home() / "Movies" / "edsl-demos"
XTERM = ROOT / "node_modules" / "@xterm" / "xterm"
ROWS, COLS = 32, 94

# Screen text of first-run setup that needs a person: theme choice and sign-in.
ONBOARDING = {
    "pi": (),
    "claude-code": ("Choose the text style", "Select login method"),
}

# Screen text each agent shows when a folder has not been trusted yet.
TRUST_PROMPTS = {
    "pi": ("Trust project folder?",),
    "claude-code": ("trust this folder", "trust the files in this folder"),
}


def demo_variables(demo):
    """Environment that keeps a demo account's agent config and EDSL install under DEMO.

    HOME stays unchanged: on macOS the agent's sign-in lives in the login keychain,
    which the system finds through the real home folder.
    """
    return {
        "CLAUDE_CONFIG_DIR": str(demo / "claude"),
        "XDG_DATA_HOME": str(demo / "share"),
        "XDG_BIN_HOME": str(demo / "bin"),
    }


def agent_environment(demo):
    """Return the caller's environment, or one for a demo account rooted at DEMO."""
    env = dict(os.environ)
    env["PATH"] = env.pop("AGENT_VIDEO_CALLER_PATH", env["PATH"])
    caller_venv = env.pop("AGENT_VIDEO_CALLER_VENV", env.get("VIRTUAL_ENV"))
    env.pop("VIRTUAL_ENV", None)
    if demo:
        # The demo account's own launcher wins over any ep in the caller's PATH or venv.
        env.update(demo_variables(demo))
        env["PATH"] = os.pathsep.join([str(demo / "bin"), env["PATH"]])
        # The demo account has no claude.ai connectors; without this Claude Code shows a notice.
        env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
        # ep reads the demo's own .env; provider keys would bypass Expected Parrot's hosted models.
        for name in list(env):
            if name.endswith(("_API_KEY", "_API_TOKEN", "_AUTH_TOKEN")):
                del env[name]
    elif caller_venv:
        env["VIRTUAL_ENV"] = caller_venv
    env.update(TERM="xterm-256color", COLORTERM="truecolor")
    return env


def ep_executables(env):
    found = {shutil.which("ep", path=env["PATH"])}
    data = Path(env.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    shared = data / "edsl/harness-venv/bin/ep"
    if shared.exists():
        found.add(str(shared))
    return sorted(path for path in found if path)


def agent_command(agent, events, scratch, env, args):
    """Return the executable and arguments that start AGENT with turn events in EVENTS."""
    if agent == "pi":
        if args.cont or args.resume or args.allow or args.skip_permissions or args.demo:
            raise ValueError("--demo, --continue, --resume, --allow and --skip-permissions apply to claude-code.")
        env["PI_SCREENCAST_EVENTS"] = str(events)
        return "pi", ["--no-session", "-e", str(ROOT / "pi-progress.ts")]

    def note(event):
        return f"printf '%s\\n' {event} >> {shlex.quote(str(events))}"

    allow = [f"Bash({path}:*)" for path in ["ep", *ep_executables(env)]]
    if args.demo:
        # Agents often pipe ep's JSON through these; a demo account holds nothing else to reach.
        allow += ["Bash(python3:*)", "Bash(python:*)", "Bash(jq:*)"]
    settings = {
        "hooks": {
            # The hook's input names the session, so a later take can resume it.
            "SessionStart": [{"hooks": [{"type": "command", "command":
                f"(cat; echo) >> {shlex.quote(str(scratch / 'sessions.jsonl'))}; " + note("ready")}]}],
            "Stop": [{"hooks": [{"type": "command", "command": note("done")}]}],
            "Notification": [
                {"matcher": "permission_prompt",
                 "hooks": [{"type": "command", "command": note("blocked")}]}
            ],
        },
        "permissions": {"allow": allow + list(args.allow)},
        # Suggested next prompts would appear as gray text in the recording's input box.
        "promptSuggestionEnabled": False,
        "spinnerTipsEnabled": False,
    }
    # Servers from .mcp.json files at or above the folder, such as ~/.mcp.json, would ask
    # whether to load them. Decline them; the agent's own plugin servers still run.
    project_servers = []
    for folder in [args.workdir_path, *args.workdir_path.parents]:
        config = folder / ".mcp.json"
        if config.is_file():
            try:
                project_servers += list(json.loads(config.read_text()).get("mcpServers", {}))
            except (OSError, ValueError, AttributeError):
                pass
    if project_servers:
        settings["disabledMcpjsonServers"] = sorted(set(project_servers))
    if args.skip_permissions:
        # Otherwise Claude Code asks once to confirm bypass mode, before the first prompt.
        settings["skipDangerousModePermissionPrompt"] = True
    key_file = args.demo / "anthropic-key" if args.demo else None
    if key_file and key_file.exists():
        # A helper keeps the key out of the environment the agent's commands inherit.
        settings["apiKeyHelper"] = f"cat {shlex.quote(str(key_file))}"
    path = scratch / "claude-settings.json"
    path.write_text(json.dumps(settings, indent=2))
    # A demo account's user settings are clean and carry its skills. Otherwise only the
    # recorder's rules apply, whatever the caller's own settings allow.
    sources = "user,project,local" if args.demo else "project,local"
    command = ["--settings", str(path), "--setting-sources", sources]

    command += ["--permission-mode", "bypassPermissions" if args.skip_permissions
                    else args.permission_mode or ("auto" if args.demo else "acceptEdits")]
    if args.cont:
        command.append("--continue")
    if args.resume:
        command += ["--resume", args.resume]
    return "claude", command


def write_private(path, text):
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    path.write_text(text, encoding="utf-8")


def setup_demo(demo, env_file, requirement):
    """Create a demo account in DEMO from keys in ENV_FILE, with no browser or sign-in."""
    from dotenv import dotenv_values

    keys = dotenv_values(env_file)
    if not keys.get("EXPECTED_PARROT_API_KEY"):
        raise ValueError(f"{env_file} has no EXPECTED_PARROT_API_KEY.")
    study = demo / "study"
    study.mkdir(parents=True, exist_ok=True)
    # Only the Expected Parrot key: provider keys would bypass its hosted models.
    write_private(demo / ".env", f"EXPECTED_PARROT_API_KEY={keys['EXPECTED_PARROT_API_KEY']}\n")
    if keys.get("ANTHROPIC_API_KEY"):
        write_private(demo / "anthropic-key", keys["ANTHROPIC_API_KEY"] + "\n")
    else:
        print(f"{env_file} has no ANTHROPIC_API_KEY; sign in to Claude Code in the demo account yourself.",
              file=sys.stderr)

    env = agent_environment(demo)
    env["EDSL_REQUIREMENT"] = requirement
    installer = ROOT.parent / "harnesses" / "install.sh"
    print(f"Installing EDSL from {requirement} into {demo}...", file=sys.stderr, flush=True)
    subprocess.run(["bash", str(installer), "claude-code"], cwd=demo, env=env, check=True,
                   stdout=subprocess.DEVNULL)

    # The demo account's own Claude Code state: first-run setup done, study folder trusted.
    state_path = demo / "claude" / ".claude.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    state.update(hasCompletedOnboarding=True, theme=state.get("theme", "dark"))
    state.setdefault("projects", {}).setdefault(str(study.resolve()), {})["hasTrustDialogAccepted"] = True
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2))
    print(f"Demo account ready. Record with: --demo {shlex.quote(str(demo))} "
          f"--workdir {shlex.quote(str(study))}")


def ffmpeg(*args):
    from imageio_ffmpeg import get_ffmpeg_exe

    subprocess.run(
        [get_ffmpeg_exe(), "-nostdin", "-v", "error", *map(str, args)], check=True
    )


def make_gif(source, target, args):
    # Never upscale. One palette for the entire clip keeps terminal colors stable.
    filters = (
        f"setpts=PTS/{args.speed},fps={args.fps},scale='min(iw,{args.width})':-1:flags=lanczos,"
        f"split[a][b];[a]palettegen=max_colors={args.colors}:stats_mode=diff[p];"
        "[b][p]paletteuse=dither=none:diff_mode=rectangle"
    )
    input_flags = ["-ignore_loop", "1"] if source.suffix.lower() == ".gif" else []
    ffmpeg(*input_flags, "-i", source, "-vf", filters, "-loop", "0", target)


SCREEN_TEXT = """() => {
    // Join soft-wrapped rows so long values such as URLs stay whole.
    const buf = term.buffer.active, out = [];
    for (let i = 0; i < buf.length; i++) {
        const line = buf.getLine(i);
        if (!line) continue;
        const text = line.translateToString(true);
        if (line.isWrapped && out.length) out[out.length - 1] += text; else out.push(text);
    }
    return out.join('\\n');
}"""


async def terminal_session(page, prompts, workdir, scratch, args):
    import pexpect

    events = scratch / "events"
    events.touch()
    await page.set_content(
        '<style>html,body{margin:0;background:#151719}#term{padding:12px 16px}</style><div id="term"></div>'
    )
    await page.add_style_tag(path=XTERM / "css/xterm.css")
    await page.add_script_tag(path=XTERM / "lib/xterm.js")
    await page.evaluate(
        f"""() => {{
        window.term = new Terminal({{cols:{COLS},rows:{ROWS},fontSize:18,fontFamily:'Menlo,monospace',
            cursorBlink:false,scrollback:100000,theme:{{background:'#151719',foreground:'#eeefea'}}}});
        term.open(document.getElementById('term'));
    }}"""
    )
    env = agent_environment(args.demo)
    name, argv = agent_command(args.agent, events, scratch, env, args)
    executable = shutil.which(name, path=env["PATH"])
    if not executable:
        raise ValueError(f"The {name} executable must be on PATH.")
    child = pexpect.spawn(
        executable, argv, cwd=str(workdir), dimensions=(ROWS, COLS), echo=False, env=env
    )
    transcript = ""
    try:
        await page.expose_function(
            "reply", lambda s: os.write(child.child_fd, s.encode())
        )
        await page.evaluate("() => term.onData(s => window.reply(s))")
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        os.set_blocking(child.child_fd, False)

        async def pump():
            while child.isalive():
                try:
                    chunk = os.read(child.child_fd, 65536)
                except BlockingIOError:
                    await asyncio.sleep(0.02)
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                await page.evaluate(
                    "s => new Promise(done => term.write(s, done))",
                    decoder.decode(chunk),
                )

        output = asyncio.create_task(pump())
        trusted = False

        async def wait_for(event, count):
            nonlocal trusted
            # Startup needs no model work, so a stuck start fails quickly.
            limit = min(args.timeout, 90) if event == "ready" else args.timeout
            deadline = asyncio.get_running_loop().time() + limit
            while asyncio.get_running_loop().time() < deadline:
                if output.done():
                    await output
                    raise RuntimeError(f"{name} exited before completing the recording.")
                lines = events.read_text().splitlines()
                if "failed" in lines:
                    raise RuntimeError(f"{name} reported a failed or aborted turn. Check its provider login.")
                if "blocked" in lines:
                    raise RuntimeError(
                        f"{name} asked for permission. Add the tool with --allow "
                        "(for example --allow 'Bash(python3:*)') and record again."
                    )
                if lines.count(event) >= count:
                    return
                if event == "ready":
                    screen = (await page.evaluate(SCREEN_TEXT)).casefold()
                    if any(text.casefold() in screen for text in ONBOARDING[args.agent]):
                        prefix = "".join(
                            f"{key}={shlex.quote(value)} "
                            for key, value in (demo_variables(args.demo) if args.demo else {}).items()
                        )
                        raise RuntimeError(
                            f"{name} needs first-run setup. Run `cd {shlex.quote(str(workdir))} && "
                            f"{prefix}{name}` once, finish signing in, then record again."
                        )
                    if any(text.casefold() in screen for text in TRUST_PROMPTS[args.agent]):
                        if not args.created_workdir:
                            raise RuntimeError(
                                f"Open {name} in {workdir} once and answer the folder trust question first."
                            )
                        if not trusted:
                            # Only the empty folder this recorder created is trusted automatically.
                            trusted = True
                            await asyncio.sleep(0.5)
                            os.write(child.child_fd, b"\r")
                await asyncio.sleep(0.15)
            raise RuntimeError(
                f"Timed out waiting for {name} ({event}). Check login or interactive prompts in the project."
            )

        try:
            await wait_for("ready", 1)
            await asyncio.sleep(1.2)
            for number, prompt in enumerate(prompts, 1):
                print(
                    f"Recording prompt {number} of {len(prompts)}",
                    file=sys.stderr,
                    flush=True,
                )
                for ch in prompt:
                    os.write(child.child_fd, ch.encode())
                    await asyncio.sleep(0.028)
                await asyncio.sleep(0.5)
                os.write(child.child_fd, b"\r")
                await wait_for("done", number)
                await asyncio.sleep(1.5)
            await asyncio.sleep(4)
        finally:
            transcript = await page.evaluate(SCREEN_TEXT)
            output.cancel()
            await asyncio.gather(output, return_exceptions=True)
    finally:
        child.close(force=True)
        (scratch / "transcript.txt").write_text(transcript.rstrip() + "\n", encoding="utf-8")


async def record(prompts, workdir, scratch, args):
    from playwright.async_api import async_playwright

    if not (XTERM / "lib/xterm.js").is_file():
        raise ValueError(
            f"Run npm ci --prefix {ROOT} to install the terminal renderer."
        )
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            size = {"width": 1100, "height": 722}
            ctx = await browser.new_context(
                viewport=size, record_video_size=size, record_video_dir=scratch
            )
            page = await ctx.new_page()
            try:
                await terminal_session(page, prompts, workdir, scratch, args)
            finally:
                await ctx.close()
            return await page.video.path()
        finally:
            await browser.close()


def positive(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def main():
    parser = argparse.ArgumentParser(prog="agent-video", description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    rec = commands.add_parser(
        "record", help="run one agent turn per nonblank line and save an MP4 and transcript"
    )
    rec.add_argument("source", type=Path, metavar="PROMPTS.txt")
    rec.add_argument(
        "--agent", choices=sorted(TRUST_PROMPTS), default="claude-code",
        help="coding agent to record (default claude-code)",
    )
    rec.add_argument(
        "--workdir",
        type=Path,
        help="existing project folder (defaults to DIR/study with --demo, otherwise a temporary folder)",
    )
    rec.add_argument(
        "--demo", type=Path, metavar="DIR",
        help="claude-code: use the demo account in DIR (Claude Code config, EDSL install), set up by harnesses/install.sh",
    )
    rec.add_argument(
        "--continue", dest="cont", action="store_true",
        help="claude-code: continue the folder's most recent conversation",
    )
    rec.add_argument(
        "--resume", metavar="SESSION",
        help="claude-code: resume this conversation, e.g. the one a take's .session file names",
    )
    rec.add_argument(
        "--allow", action="append", default=[], metavar="RULE",
        help="claude-code: another permission rule to allow, e.g. 'Bash(python3:*)'; repeatable",
    )
    rec.add_argument(
        "--permission-mode", metavar="MODE",
        help="claude-code: permission mode (default auto with --demo, otherwise acceptEdits)",
    )
    rec.add_argument(
        "--skip-permissions", action="store_true",
        help="claude-code: bypass all permission prompts; requires --demo",
    )
    rec.add_argument(
        "--timeout", type=positive, default=240, help="seconds per turn (default 240)"
    )
    demo = commands.add_parser(
        "setup-demo", help="create a demo account from a .env file, with no browser or sign-in"
    )
    demo.add_argument("demo_dir", type=Path, metavar="DIR")
    demo.add_argument("--env-file", type=Path, required=True,
                      help="file with EXPECTED_PARROT_API_KEY and optionally ANTHROPIC_API_KEY")
    demo.add_argument("--edsl", default=str(ROOT.parent),
                      help="EDSL requirement to install (default: this checkout)")
    gif = commands.add_parser("gif", help="convert a video to a looping GIF")
    compress = commands.add_parser(
        "compress", help="make a smaller copy of an animated GIF"
    )
    for cmd, fps, width, colors in [(gif, 10, 1100, 128), (compress, 6, 800, 64)]:
        cmd.add_argument("source", type=Path)
        cmd.add_argument(
            "--fps",
            type=positive,
            default=fps,
            help=f"frames per second (default {fps})",
        )
        cmd.add_argument(
            "--width",
            type=positive,
            default=width,
            help=f"maximum pixel width (default {width})",
        )
        cmd.add_argument(
            "--colors",
            type=int,
            default=colors,
            help=f"palette size, 4–256 (default {colors})",
        )
        cmd.add_argument(
            "--speed", type=float, default=1.0,
            help="playback speed; 2 halves the length (default 1)",
        )
    for cmd in (rec, gif, compress):
        cmd.add_argument(
            "-o",
            "--output",
            type=Path,
            help="output file (default: ~/Movies/edsl-demos)",
        )
    args = parser.parse_args()
    if args.action == "setup-demo":
        setup_demo(args.demo_dir.expanduser().absolute(), args.env_file.expanduser().resolve(strict=True),
                   args.edsl)
        return
    source = args.source.resolve(strict=True)
    suffix = ".mp4" if args.action == "record" else ".gif"
    stem = source.stem + ("-small" if args.action == "compress" else "")
    dest = (args.output or MOVIES / (stem + suffix)).expanduser().absolute()
    if dest.suffix.lower() != suffix:
        parser.error(f"output must end in {suffix}")
    transcript_dest = dest.with_name(dest.stem + ".transcript.txt")
    for path in (dest, transcript_dest) if args.action == "record" else (dest,):
        if path.exists():
            parser.error(f"{path} already exists. Choose a new output with -o.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        scratch = Path(temp)
        target = scratch / ("output" + suffix)
        if args.action == "record":
            prompts = [
                s.strip()
                for s in source.read_text(encoding="utf-8").splitlines()
                if s.strip()
            ]
            if not prompts or any(
                s.startswith(("!", "/")) or not s.isprintable() for s in prompts
            ):
                parser.error(
                    "use one plain-language prompt per line in a nonempty UTF-8 file"
                )
            if args.demo:
                args.demo = args.demo.expanduser().resolve(strict=True)
            if args.skip_permissions and not args.demo:
                parser.error("--skip-permissions requires --demo")
            args.created_workdir = False
            if args.workdir:
                workdir = args.workdir.expanduser().resolve(strict=True)
            else:
                workdir = (args.demo or scratch) / "study"
                if not workdir.exists():
                    workdir.mkdir()
                    args.created_workdir = True
                if args.demo and not workdir.resolve().is_relative_to(args.demo):
                    parser.error("demo study folder must stay inside the demo directory")
            if not workdir.is_dir():
                parser.error("--workdir must be a directory")
            args.workdir_path = workdir
            try:
                raw = asyncio.run(record(prompts, workdir, scratch, args))
            except BaseException:
                # Keep the screen text of a failed take; it shows what the agent was waiting on.
                if (scratch / "transcript.txt").exists():
                    shutil.copyfile(scratch / "transcript.txt", transcript_dest)
                    print(f"Transcript of the failed take: {transcript_dest}", file=sys.stderr)
                raise
            finally:
                # Keep the ID even if recording or encoding the take fails.
                sessions = scratch / "sessions.jsonl"
                if sessions.exists():
                    for line in reversed(sessions.read_text().splitlines()):
                        try:
                            session_id = json.loads(line).get("session_id")
                        except json.JSONDecodeError:
                            continue  # The final hook may have been interrupted.
                        if session_id:
                            dest.with_suffix(".session").write_text(session_id + "\n")
                            print(f"Resume this conversation with --resume {session_id}", file=sys.stderr)
                            break
            ffmpeg(
                "-i",
                raw,
                "-an",
                "-c:v",
                "libx264",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                target,
            )
        else:
            if args.speed <= 0:
                parser.error("--speed must be positive")
            if not 4 <= args.colors <= 256:
                parser.error("--colors must be between 4 and 256")
            if args.action == "compress" and source.suffix.lower() != ".gif":
                parser.error("compress expects a GIF")
            make_gif(source, target, args)
            if (
                args.action == "compress"
                and args.speed == 1.0
                and target.stat().st_size >= source.stat().st_size
            ):
                shutil.copyfile(source, target)
                print(
                    "The original GIF was already smaller; kept its encoding.",
                    file=sys.stderr,
                )
        os.link(target, dest)
        transcript = scratch / "transcript.txt"
        if transcript.exists():
            shutil.copyfile(transcript, transcript_dest)
    print(f"{dest} ({dest.stat().st_size:,} bytes)")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
