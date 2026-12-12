"""Harbor agents sharing the EDSL startup guidance."""

import shlex

from harbor.agents.installed.claude_code import ClaudeCode
from harbor.agents.installed.opencode_v2 import OpenCodeV2
from harbor.agents.installed.pi import Pi
from vignette_agent import ScriptedResearcher


class PanelAgent(ScriptedResearcher):
    async def exec_as_agent(self, environment, command, env=None, **kwargs):
        if self.archive:
            env = {**(env or {}), **self.archive}
        return await super().exec_as_agent(environment, command, env=env, **kwargs)


class RouterPrompt(PanelAgent):
    def build_cli_flags(self):
        return (
            super().build_cli_flags()
            + " --append-system-prompt "
            + shlex.quote(self.guidance)
        )


class ResearchPi(RouterPrompt, Pi):
    pass


class ResearchClaude(RouterPrompt, ClaudeCode):
    pass


class ResearchOpenCode(PanelAgent, OpenCodeV2):
    async def after_turn(self, environment, turn, context, last):
        # OpenCode overwrites its event stream on every resume.
        if last:
            return
        # Harbor normally downloads the logs only after the final turn.
        await environment.download_file(
            str(self.environment_logs_dir / self._OUTPUT_FILENAME),
            self.logs_dir / self._OUTPUT_FILENAME,
        )
        self._native_session_id = next(
            event["sessionID"]
            for event in self._parse_stdout()
            if event.get("sessionID")
        )
        # Leave Harbor’s final context empty so it converts the last turn.
        self.populate_context_post_run(context.model_copy())
        for filename in ("opencode-v2.txt", "trajectory.json"):
            source = self.logs_dir / filename
            source.rename(self.logs_dir / f"turn-{turn}-{filename}")

    def _build_register_config_command(self):
        path = shlex.quote(str(self._config_directory / "AGENTS.md"))
        return (
            super()._build_register_config_command()
            + f" && printf '%s\\n' {shlex.quote(self.guidance)} > {path}"
        )
