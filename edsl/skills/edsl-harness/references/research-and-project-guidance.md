# Research packages and project files

`ep search "<research decision or method>"` searches configured collections and playbooks alongside packages and skills. Follow a relevant `data.results[].next_command`. Use `--collection OWNER/ALIAS` to scope a search and `ep search-sources` to inspect its sources. For a blinded study, choose the method before inspecting responses.

Search companion packages by method, e.g. conjoint design (Green) or stable matching (Roth). Read the package workflow via its `guide_command`. After installation follow its `installed_guide_command` and project-specific `installed_next_command` when present. [Expected Parrot package directory](https://github.com/expectedparrot/directory)

In a project with `.ep-workflow/`, `ep workflow status` shows sign-offs and `ep workflow audit-files --csv review.csv` compares files with recorded receipts. For reusable Survey, AgentList, ScenarioList, ModelList and Jobs packages see `edsl:edsl-study-files`. Keep inference separate from importing their construction code.

To collect a research brief through Humanize, keep its respondent URL and UUID separate from the participant study. Retrieve the completed brief with `ep humanize responses UUID --output brief-answers.ep`.
