# Research packages and project files

`ep search "<research decision or method>"` searches configured collections and playbooks alongside packages and skills. Follow a relevant `data.results[].next_command`. Use `--collection OWNER/ALIAS` to scope a search and `ep search-sources` to inspect its sources. For a blinded study, choose the method before inspecting responses.

Search companion packages by method, e.g. conjoint design (Green) or stable matching (Roth). Read the package workflow via its `guide_command`. After installation follow its `installed_guide_command` and project-specific `installed_next_command` when present. [Expected Parrot package directory](https://github.com/expectedparrot/directory)

In a project with `.ep-workflow/`, `ep workflow status` shows sign-offs and `ep workflow audit-files --csv review.csv` compares files with recorded receipts. For reusable Survey, AgentList, ScenarioList, ModelList and Jobs packages see `edsl:edsl-study-files`. Keep inference separate from importing their construction code.

To collect a research brief through Humanize, keep its respondent URL and UUID separate from the participant study. Retrieve the completed brief with `ep humanize responses UUID --output brief-answers.ep`.

## Ask the researcher in this conversation

If the host advertises EDSL user-input cards, build a small local `.ep` Survey with native `ep surveys` commands and run `ep ask brief.ep --output brief.answers.json`. This asks the person in the current conversation, not simulated respondents. The command returns `data.state: awaiting_user`. Stop dependent work until the host resumes the conversation with the saved response. Never supply answers on the user's behalf.

Inspect the response's `status`, `answers` keyed by question name, and `skipped` names. Cancellation and skipping are not consent or answers. The receipt includes the frozen EDSL Survey and its SHA-256. It is JSON, not an EDSL Results object. Keep this clarification survey separate from the study's participant questionnaire.

The initial cards support static free-text, multiple-choice and checkbox questions with string options. They reject custom routing, memory, templating, randomization, sampling, shared-state steps and probabilistic responses. Without a connected host, `ep ask` returns `USER_INPUT_UNAVAILABLE`. Ask in ordinary chat or use an available host tool.

## Diagnose cloud access

`data.key_status` from `ep auth status` is `valid`, `rejected`, `missing`, or `unchecked`. `unchecked` means that a key is configured but the server could not confirm it, for example without network access; `data.authenticated` is still true then. If the key is missing or rejected, run `ep auth login` when network access is available, complete its browser flow, then check again. Sign-in saves the key for the user account, so it works in every directory. A key in the project's `.env`, then one in the environment, takes precedence; `data.api_key_path` names the file in use. `ep auth login --project` saves to `.env` instead. Never print or copy API keys into prompts.

When a cloud command fails, run `ep check --timeout 10` in the same execution environment. Inspect its reported configuration source and `checks.reachable` and `checks.authenticated` (in `error.details` on failure). Confirm the check uses the same configuration as the failed command.

- For DNS, connection, or timeout errors, inspect the agent session's network and sandbox permissions first. If network access is disabled, say so and suggest enabling it for the session. Use a permitted network approval mechanism when available. Do not bypass restrictions. If access is enabled, investigate the configured host, DNS, proxy, or service availability.
- For an explicit credential rejection from the server, investigate the key or login. Replacing a key or adding `.env` will not restore blocked network access.
- A successful browser or HTTP-tool request does not establish that the process running `ep` has the same network access.

After access is restored, retry the original CLI operation. For a create or submit request whose outcome is uncertain, check remote state first to avoid duplicates. While access remains blocked, finish useful local work and state what has and has not been published or run.
