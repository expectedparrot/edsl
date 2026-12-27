"""Deliver scripted researcher turns to a Harbor agent in one session."""

import json
from pathlib import Path
import shlex

from harbor.agents.installed.codex import Codex

ROUTER = (
    "Work as an EDSL research assistant. Before starting the task, run "
    "`ep skills show expectedparrot` and follow its task-specific guidance. "
    "Use local EDSL guidance when remote discovery is unavailable. "
    "Save reusable EDSL objects in /study. Work offline. Only the supplied "
    "local fixtures may be used for remote operations."
)


class ScriptedResearcher:
    guidance = ROUTER
    archive = None

    def configure_researcher(self):
        pass

    async def after_turn(self, environment, turn, context, last):
        pass

    async def run(self, instruction, environment, context):
        work = self.logs_dir.parents[3]
        name = self.logs_dir.parent.name.split("__")[0]
        script = json.loads((work / "scripts" / f"{name}.json").read_text())
        if instruction.strip() != script["messages"][0]["content"].strip():
            raise ValueError("Unexpected first researcher message")
        self.guidance = ROUTER
        if script["remote"]:
            self.guidance += (
                " The ep CLI is connected to a local archive of existing remote jobs"
                " and results. You can query it offline."
            )
            result = await self.exec_as_root(environment, command="cat /root/endpoint")
            self.archive = json.loads(result.stdout)
        self.configure_researcher()
        for turn, message in enumerate(script["messages"], 1):
            incoming = work / "late" / name / str(turn)
            if incoming.exists():
                await self.exec_as_agent(
                    environment,
                    command=(
                        f"mkdir -p /logs/agent/turns/{turn - 1} && "
                        f"cp -R /study /logs/agent/turns/{turn - 1}/workspace"
                    ),
                )
                for f in incoming.rglob("*"):
                    if f.is_file():
                        dest = Path("/study") / f.relative_to(incoming)
                        await self.exec_as_agent(
                            environment,
                            command="mkdir -p " + shlex.quote(str(dest.parent)),
                        )
                        await environment.upload_file(
                            source_path=f, target_path=str(dest)
                        )
                        await self.exec_as_root(
                            environment,
                            command="chown node:node " + shlex.quote(str(dest)),
                        )
            self._resume = turn > 1
            await super().run(message["content"], environment, context)
            await self.after_turn(
                environment, turn, context, turn == len(script["messages"])
            )


class ResearchCodex(ScriptedResearcher, Codex):
    def configure_researcher(self):
        self._base_config["developer_instructions"] = self.guidance
        if self.archive:
            self._base_config["shell_environment_policy"] = {"set": self.archive}

    async def after_turn(self, environment, turn, context, last):
        await self.exec_as_agent(
            environment,
            command=(
                f"cp /logs/agent/codex.txt /logs/agent/turn-{turn}.jsonl && "
                'grep -q "turn.completed" /logs/agent/codex.txt'
            ),
        )
