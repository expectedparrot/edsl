# PI-driven studies (Claude Code prototype)

You give a PI your intent and a budget once. The PI then runs the study by
dispatching `researcher` subagents, reviewing their evidence and recording
decisions. It comes back to you only for things it may not decide.

```
You ──intent, budget──▶ PI (main session, template/CLAUDE.md)
                          │ milestone briefs        ▲ DONE / BLOCKED + evidence paths
                          ▼                         │
                        researcher (.claude/agents/researcher.md)
        guard hook (.claude/hooks/guard.py) checks every Bash/Edit/Write from both
```

## Start a study

```bash
harnesses/pi/start.sh ~/studies/anchoring --budget 3 --deadline 2027-01-15
# --intent FILE to use your own (default: intents/anchoring.md)
# run the same command again later to resume
```

`start.sh` copies the template, links the EDSL skills, copies the intent to
`project/intent.md`, fills in `budget.json` (including the starting balance) and
launches the PI. It finds the Expected Parrot key in `$EXPECTED_PARROT_API_KEY`,
then in a saved `ep auth login`, then in this repo's `.env`, and never writes it
to the study folder.

By hand:

```bash
harnesses/pi/new_project.sh ~/studies/my-study   # copies template/, links EDSL skills
cd ~/studies/my-study
export EXPECTED_PARROT_API_KEY=...                # or: ep auth login (the guard needs `ep balance`)
claude
```

Then say something like "Start the kickoff. I want to know ...". The PI
interviews you, writes `project/brief.md`, and asks you to fill in
`project/budget.json`. Take `start_balance_usd` from `ep balance`.

## What enforces what

| Rule | Enforced by |
|---|---|
| Interview once, then decide; escalate gaps in the brief, scope changes and budget increases | PI prompt (`CLAUDE.md`) |
| Researcher stays within its milestone, returns BLOCKED for scope questions | Researcher prompt |
| Prolific, deliveries, voice calls, push/share/publish/delete need you | Hook: `ask` |
| Edits to `budget.json`, `brief.md`, `.claude/` need you | Hook: `ask` |
| Paid `ep run` over `escalate_fraction` of the remaining budget, or unpriceable | Hook: `ask` |
| Paid `ep run` over the remaining budget | Hook: `deny` |

Spending is `start_balance_usd` minus the current `ep balance`, so it doesn't
depend on the agents logging costs. The catch is that other use of the same
account counts against the study. Every hook decision is appended to
`project/guard.log`.

## Known limits

- The hook's regexes stop accidents, not a determined adversary. For example, a
  Python script that calls Coop directly gets past them.
- `ep run --background` is checked at launch. Its spending appears in the
  balance afterwards.
- "ask" decisions prompt whoever is at the terminal. For runs left unattended,
  turn them into `deny` and let the PI escalate when you return.
- The PI and researcher run on similar models, so the PI's review isn't
  independent validation.

## Next steps

- Use `ep workflow` gates, with user-only attestation for launch and final
  findings.
- Move to a headless harness (two processes sharing `project/`) for long runs.
