# Changelog

## [1.0.9] - Unreleased
### Removed
- **Built-in Scenario PDF extraction**: Removed `Scenario.from_pdf()`, `Scenario.from_pdf_to_image()`, their factory helpers, and the `pdf`/`pdf_to_image` ScenarioList sources. Attach original PDFs with `Scenario({"doc": FileStore("document.pdf")})` or `Scenario.from_file(..., field_name="doc")`; use an external PDF library for page text or images. See the [migration examples](https://docs.expectedparrot.com/en/latest/scenarios#pdf-text). (#2413)

### Added
- **Interactive HTML pages** — The `edsl-interactive-html-pages` skill helps research assistants choose a visualization and build a single Expected Parrot HTML file with embedded data. Its offline example supports group comparisons, heatmaps, bar charts, table search, sorting and CSV downloads.
- **Surveys stay pullable**: A pushed survey `.ep` now gets Coop's newer versions only through its shared git repo, so `ep pull` keeps working after edits in the editor or the Builder. Opening such a survey still brings it up to date, now from that repo; a copy with unpushed work is left as it is, with a warning. `ep push` goes to git first and stops when Coop has a version the package lacks. Saving no longer contacts Coop or replaces your edit.
- **[Conversational survey links](https://docs.expectedparrot.com/en/latest/humanize_conversations)** — Share a link where an AI interviewer asks a published survey's questions, in writing or on a live call. Create and manage links with `ep humanize conversation` or `Coop.create_conversation_link()`, and set the most credits each can spend.
- **Search all your sessions**: `ep search --type research_agent_session` now finds your Research Agent chats as well as saved sessions, when the server supports it. Chats have `is_chat: true` and a link that opens them. Star and download filters match only saved sessions.
- **[Paired simulation comparisons](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#compare-paired-experiments)** — Derive outcomes from recorded rows with `Simulation.measure` or add them offline with `ep state measure`. Compare matched seeds and joint outcomes across treatments and mechanisms with `ep causal compare --patterns`, inspect exceptional trials and replay their measured histories offline.
- **[Causal studies of simulation outcomes](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#test-one-hypothesis-under-different-market-rules)** — Use `ep causal outcome` and `ep causal bind` to run one hypothesis under different mechanisms. Compare treatment means with `ep causal fit --cells`. Examples include a double auction and a posted price.
- **[Incremental causal design](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#build-a-causal-study-with-the-cli)** — Build and revise studies using `ep causal`. Preview each role’s inputs, check expected visibility, assign a decision externally and fit equations from saved runs.
- **[Causal simulation experiments](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#from-hypotheses-to-structural-causal-models)** — Draft roles, private decisions and signed paths from a hypothesis. Turn a decision into an intervention, run factorial designs and fit recursive linear structural equations. Compare interventions and inspect an auction replication.
- **[Moving residents](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#moving-residents-and-local-encounters)** — Read each member’s current views, filter model calls and pair agents within venues. Explore a two-day town with 25 residents, inspectable routes and conversations.
- **[Simulation memory and replay](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#memory-and-reflection)** — Give machines a memory stream, retrieve relevant entries for model decisions and retain the evidence for reflections. Replay saved decisions offline, inspect state after each command group and explore the lantern walk example in a pixel-art town. The Rust compiler now supports stable sorting by computed keys.
- **[Simulation model comparison](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#comparing-models-on-shared-folds)** — Save calibration plans as JSON, compare candidates on the same held-out records and keep related observations together. Inspect predictions, fold scores and parameter estimates in EDSL datasets or review an HTML summary.
- **[Empirical simulation calibration](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#calibrating-a-simulation-to-observations)** — Fit simulations to individual records or summary targets. Report performance on unseen observations, inspect subgroup errors and compare predicted choices with training shares.
- **[Simulation parameter estimation](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#estimating-simulation-parameters)** — Fit standalone simulations and equilibrium plans with simulated moments or one-step and two-step GMM in Rust. Inspect the numerical Jacobian, standard errors, seed validation and convergence history.
- **[Simulation equilibrium](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#equilibrium-and-best-responses)** — Compile fixed-point updates, grouped empirical distributions and finite best responses to Rust. Compare paired deviations on fresh seeds and inspect convergence by grid cell. Examples cover congestion, inventory, job search and differentiated-product pricing.
- **[Discrete choice models](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#discrete-choice-models)** — Fit or import multinomial and mixed logit models, save them as JSON and sample alternatives in Python or compiled Rust. Mixed logit keeps each actor’s preferences stable across decisions.
- **[Declarative processes](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#declarative-processes)** — Describe arrivals, priority queues, timeouts and service with `Process`. The new `edsl-simulations` skill covers standalone models and `edsl-shared-state` covers state shared across survey interviews. Run paired trials across resource capacities with `.grid(...).replicate(n)` in Python or compiled Rust.
- **Discrete-event simulations** — Use `Event`, `EventCalendar` and `InterruptibleTimer` in serializable EDSL machines to schedule timeouts, order simultaneous events, pause work and model queues. Compose priority resources, bounded stores and nested event waits with `Resource`, `Store` and `EventCondition`. The typed Rust compiler can turn compatible sorted sequences into stable priority queues. See the [simulation guide](https://docs.expectedparrot.com/en/latest/shared-state/simulation-plans#discrete-events) and the SimPy comparisons in `examples/simpy_models`.
- **Tool calls in sessions**: A `ResearchAgentSession` message can hold `tool_calls`, each with the tool's name, input, output and whether it failed. The HTML reader shows them collapsed, `ep inspect` counts them, and `without_tool_calls()` returns a copy with only what was said.
- **Reports**: The new `edsl-reports` skill has agents write reports as folders of Markdown and figures, with the data and code when the reader should be able to rebuild them. Export one to HTML or PDF, or push it to Expected Parrot. The agent install now includes Pandoc, and PDF export no longer needs LaTeX.
- **Complete agent setup**: The agent installer now installs `edsl[agent]`, which adds printing, scanning, QR codes, spreadsheet and Word exports, charts, local survey review and browser screenshots. Errors for other missing packages give a command that installs them. `pip install edsl` still installs only the base package.
- **Account-wide sign-in**: Signing in saves the Expected Parrot key for your user account, so it works in every directory. A key in the project's `.env`, then one in `EXPECTED_PARROT_API_KEY`, takes precedence. `ep auth login --project` saves to `.env` instead, `ep auth logout` removes the saved key, and `ep auth status` shows where the key came from.
- **Humanize custom JavaScript (v1)**: Attach author-written scripts to human-survey questions via the humanize schema, run them in the respondent's browser on the `question.ready` hook, and retrieve logged behavioral events. Includes new Coop endpoints, CLI (`ep humanize events`, `custom-js-access`, `--javascript`), and docs. Gated per approved account. (#2673)
- **Agents can take humanize surveys**: New Coop methods and docs for AI agents answering human surveys through an agent link (participation modes, per-question guidance), plus a helper for humanizing with agents. (#2670, #2552)
- **Humanize schema features**: interview mode (#2469), `QuestionFileUpload` support (#2482), voice languages (#2499), image-generation questions (#2515), interview intro screen (#2523), processing/submitting indicator (#2539), lockable text-interview chat (#2540, #2541), checkbox with custom responses (#2558), progress-bar variants (#2581), matrix row randomization (#2589), routable `SurveyMessage` nodes (#2617), grouped survey navigation (#2623), survey branding (#2649), per-question time limits (#2652), hide the checkbox "Select all" button (#2640), and a humanize preview URL in the API response (#2519). (#2477, #2478, #2513, #2561)
- **New question types**: `QuestionImageGeneration` (#2515), `QuestionDiagram` (#2516), checkbox-with-custom-responses (#2558), `QuestionURL` for validated absolute URLs (#2632), and `QuestionDistribution` for categorical/binned probability elicitation (#2654).
- **Git-backed EDSL objects & `.ep` packages**: Store EDSL objects as git-backed packages, preserve survey question IDs with native `.ep` merges, and default git-backed objects to `.ep` persistence. (#2488, #2521, #2553, #2573)
- **Cost estimation (v1)**: Estimate job costs before running, including reasoning-token uncertainty in the estimate. (#2489, #2610)
- **Prompts as first-class EDSL objects**: Prompts can now be created, serialized, and managed as standalone objects. (#2672)
- **Inference services**: Meta provider (#2512) and a generic OpenAI-compatible local inference backend (#2578).
- **CLI additions**: per-model specifications (#2546), a resumable run-manifest command (#2572), evidence-backed workflow gates (#2576), and an EDSL CLI agent guide (#2528).
- **Interview execution path**: New interview invigilator execution path for text interviews. (#2472, #2494)
- **Email system (v1)**: New endpoints and docs for respondent email flows. (#2474)
- **Respondent transcripts**: Send transcripts to respondents, ping owners on submission, and view respondent transcripts in Results HTML. (#2492, #2493, #2602)
- **Probabilistic response contracts** for structured question types. (#2550)
- **Question option enhancements**: lookup-based dynamic options (#2464), an `unselected` field for carry-forward (#2511), and a designated remainder option for `QuestionBudget` (#2611).
- **Prolific**: endpoint for listing Prolific studies. (#2574)
- **Coop/humanize retrieval**: retrieve humanize comments when pulling responses (#2462), a method to retrieve the humanize schema (#2639), filter human-survey responses by start timestamp (#2624), allow humanize scenario methods with `Jobs` packages (#2607), and read remote-job error-report task history from EDSL (#2585).
- **Static loop expansion** for merged/looped surveys. (#2535)

### Improved
- **Report follow-ups**: `ep results outcomes` shows why answers failed. HTML and PDF exports size table columns by their text when the Markdown gives every column the same width.
- **Faster loading of shared-state surveys**: A survey that repeats one machine definition across its state steps now checks and decodes that definition once per load instead of once per step. (#3149)
- **Python simulations** — `Simulation.run()` now prepares declarative machines once per run and reuses checks on read-only values within each operation. Parameter grids and repeated trials benefit automatically.
- **Failed answers are reported**: After a run, EDSL prints how many answers failed, for which models and why, even with `verbose=False`. `ep run` includes the same details in its `PARTIAL_RESULTS` warning. Pass `print_exceptions=False` to turn the notice off. Timeouts worded "timed out" are now recognized as timeouts, and printing a `TaskHistory` no longer raises an error.
- **Job progress link**: Remote runs with `verbose=False` print the link to the job's progress page when the job starts.
- **Editing surveys online**: The agent guide now keeps every survey in an `.ep` file and explains how to push it, edit it online and pull the changes back.
- **Readable object names**: Objects pushed without an alias are named after their file, or the human survey's name, plus a few random characters, instead of three random words. The random characters keep the link from being guessed from the title.
- **Reliability (fail-closed)**: Fail closed on unsuccessful remote inference runs (#2606) and when completed runner tasks have no answer (#2605); preserve validation failures across execution and persistence (#2599); integrate local adaptive-survey reliability fixes (#2568). (#2614)
- **Piping & dynamic options**: render templates in individual question options (#2559), allow WithOther answers in mixed piped option lists (#2616), and pipe file-upload answers (#2501).
- **Survey flexibility**: relax the minimum to allow a single question option (#2590), allow same-group questions to use skip rules based on earlier pages (#2638), omit skipped questions from memory context (#2608), and honor/preserve pinned option orders through Runner execution and JSONL round-trips (#2634, #2635).
- **Security & performance**: add URL validation and finite timeouts to selected scenario fetch paths (#2609); CSV and HTML URL imports remain unbounded. Also add a content-stable FileStore cache key (#2543) and media input-token estimation for rate limiting (#2548).
- **CLI/output**: keep `ep run` output as a JSON envelope (#2527); `Model.available()` improvements (#2486).
- **Docs**: clean up old Sphinx docs / Mintlify migration (#2530), EP model-pricing clarification (#2591), align study-start guidance with pre-plan scaffolding (#2650).

## [1.0.7] - 2026-04-29
### Added
- **EDSL Runner**: New in-process job runner that replaces remote-only execution. Uploads `FileStore` objects to GCS concurrently with a 10-thread executor (~15s → ~2-3s for 100 files), shows live `Uploading files to GCS: x/y` progress, and short-circuits per-task `should_skip_task()` when a survey has no skip rules. (#2396, #2422, #2456)
- **Human survey previews**: Generate previewable human surveys from EDSL surveys, including support for the v1 humanize schema. (#2394, #2404, #2412)
- **Humanize schema v1 features**: Dropdown rendering for `QuestionMultipleChoice` and its subclasses (yes/no, linear-scale, Likert), slider for numerical questions, `custom_validation.select_exact_answer` for attention-check questions, and per-question custom comment-field labels. (#2412)
- **Job completion alerts**: New `alert_on_completion_config` lets users request an email or HTTP webhook when a remote job finishes. Users can also cancel a remote job from EDSL. (#2399)
- **Anthropic thinking & effort**: Extended Anthropic integration to pass through reasoning/thinking parameters and effort settings. (#2395)
- **OpenAI v2 reasoning_effort**: `reasoning_effort` is now a first-class parameter on `openai_v2` and maps to `reasoning.effort` in the Responses API. `Model(model='gpt-5.2', service_name='openai_v2', reasoning_effort='none')` works without warnings. (#2388, #2423)
- **Thinking tokens in cost tracking**: Reasoning/thinking tokens (Anthropic, OpenAI o-series, Google Gemini) are now included in cost calculations at the output-token rate and surfaced in results. (#2423, #2438)
- **Piped matrix items**: New `QuestionItemPipingProcessor` brings option-style piping to matrix question items, mirroring the patterns used by `QuestionOptionsProcessor` and `QuestionNumericalProcessor`. (#2457)
- **Git-backed storage**: Initial scaffolding for storing objects in a git-based store. (#2419)

### Improved
- **Documentation overhaul**: Comprehensive rewrite of the Mintlify docs for a social-scientist audience, with reproducibility/provenance framing, an "AI agents are not real people" caveat, refreshed Settings/Keys/Credits screenshots, EP-branded favicon, fixed `/content/explore` → `/login` links across ~130 files, default-model references updated to `gpt-5.2`, Python version bumped to 3.13 in narrative, scenario placeholders normalized to `{{ scenario.topic }}`, and many small typo/grammar fixes. (#2433, #2434, #2436, #2437)
- **Pandas version range**: Widened `pandas` dependency from `^2.1.4` to `>=2.1.4,<4` so EDSL installs cleanly into environments running pandas 3.x without forcing a downgrade. Verified against pandas 3.0.2 with the dataset/scenarios/results/surveys test suites. (#2460)
- **Branding cleanup**: Replaced "Coop" platform references with "Expected Parrot" across docs and notebooks; renamed sidebar group "Coop" → "Platform"; removed empty Interviews/Answers/Polly pages. The Python `Coop` class name is preserved. (#2389, #2433, #2436)

### Fixed
- **OpenAI v2 system prompts & token accounting**: System prompts and agent traits are now actually applied for `openai_v2` models, and the input/output token names were corrected so usage is recorded against the correct fields in results. (#2388)
- **Cost compute for Google models**: Google cost now includes thinking tokens, and `Model(model=...)` correctly aliases `model_name` instead of silently constructing a `gpt-4o` factory and patching the model name post-hoc. (#2423)
- **Free-text JSON coercion**: Free-text responses (especially those containing math notation or `{...}` braces) are no longer mis-parsed as JSON. Strings like `"... the set {a, b} and a binary operation * defined as ..."` now round-trip as text instead of being collapsed to `{'follows': 'a * a = a'}`. (#2459)
- **Free-text answer newlines**: Free-text answers are no longer incorrectly split at newlines (closes #2426). (#2438)
- **Stale async clients on repeated `.run()`**: Calling `.run()` more than once in the same Python process no longer returns `None` for all answers after the first call. The `AsyncOpenAI` client cache is now cleared before each `asyncio.run()` so cached aiohttp sessions don't leak across event loops. (#2430)
- **IPython HTML printing in terminals**: `<IPython.core.display.HTML object>` no longer leaks into terminal output. Fixes `is_notebook()` (marimo and Jupyter false-positives), routes `is_jupyter()` through the canonical detector, and gates `display(HTML(...))` calls behind `is_notebook()`. Four duplicate notebook-detection helpers consolidated. (#2428)
- **Backwards-compatible survey deserialization**: Older serialized surveys and rules now load without errors. Missing or empty `question_name_to_index` mappings are auto-injected at the rule-collection level. (#2387)
- **Skip rule round-trip**: Skip-rule definitions returned by the server are now correctly applied on EDSL response objects. (#2391)
- **Local error reports without API key**: Stop sending local error reports when the user's API key isn't set — they were silently failing with 401s. (#2438)
- **Dashboard topbar link**: Docs "Dashboard" button now points to `https://www.expectedparrot.com` instead of `/login`, letting already-logged-in users skip the login page. (#2447)
- **Misc**: Backtick escaping in templates (#2393); spelling correction (#2450); doc cleanup (#2421, #2434); serialization test data refresh after the previous release (#2386); link/quote cleanup (#2389); code sync (#2390).

## [1.0.5] - 2025-12-08
### Added
- **Results column visualization**: New `Results.show_columns()` method displays columns in hierarchical tree format using mermaid diagrams in Jupyter notebooks and ASCII trees in terminals, organized by data type (agent, answer, model, scenario, etc.).
- **Wildcard column selection**: Added `*` wildcard pattern support for flexible column selection in `ResultsSelector` class, enabling patterns like `*_cost`, `answer.*`, `prefix*suffix` for selecting multiple related columns at once.
- **Question groups**: New feature for organizing related questions together in surveys.
- **Question dropdown**: New question type for dropdown selection interfaces.

### Improved
- **Results data retrieval**: Updated `fetch_remote` method to use `coop.pull` instead of `coop.get` when fetching remote results, improving clarity and data retrieval semantics.
- **Documentation structure**: Major reorganization of documentation in `mint.json` with new groups (Getting Started, Core Concepts, Getting Data, Working with Results, etc.), improved navigation, logo configuration, and custom search with feedback options.
- **Survey rule validation**: Enhanced with proper error handling for unknown question references and improved validation for wildcard patterns.
- **Survey navigation logic**: Fixed `Survey.next_question_with_instructions` to properly account for before rules created with `add_skip_rule`.
- **Makefile workflow**: Linting now runs in parallel across modules for significant speed improvements. All test, lint, format, and doctest targets mark completion status for better CI integration.
- **Benchmarking**: Commands now use `--no-open` flag for CI-friendly operation with enhanced performance reporting and regression detection.

### Fixed
- **QuestionMultipleChoiceWithOther**: Removed unnecessary `other_instructions` parameter and fixed answer column text to properly display "{{`other_option_text`}}: [your answer]" instead of just "Other".
- **Dataset export**: Removed overriding `to_docx` method from Dataset class that was conflicting with the DatasetOperationsMixin method.
- **Documentation files**: Fixed scenarios.mdx documentation formatting.
- **Double print issue**: Resolved issue where content was being displayed twice in certain contexts.
- **Test matrix**: Removed Python 3.9 from CI test matrix to simplify support. Updated starter tutorial integration test to run only for Python 3.10.

### Changed
- **Doctest environment**: Doctest runs now set `EDSL_RUNNING_DOCTESTS=True` environment variable in both Makefile and GitHub workflow for consistent test environments.
- **CI cleanup**: GitHub tests locally now stash uncommitted changes before running tests with `act`, ensuring only committed files are tested in clean Docker environment.

## 2025-10-23
### Added
- **QuestionDemand**: New question type for collecting demand curves from language models, enabling economic analysis by asking for quantities demanded at various price points. Supports multiple numeric price points with automatic validation of non-negative quantities.
- **QuestionPydantic**: New question type for structured generation with Pydantic models. Enables extraction of structured data using Pydantic schemas with models that support structured outputs (e.g., `gpt-4o-mini`).
- **Survey generation methods**: New methods `Survey.generate_survey_from_topic()` to create surveys from topic strings with scenario placeholders, and `Survey.generate_survey_from_questions()` to generate surveys from question text lists with automatic question option suggestions.
- **ScenarioList to Agent conversion**: New `ScenarioList.to_agent_traits()` method returns a single Agent with traits for all scenarios in the list, with auto-incremented keys for duplicates.
- **EDSL Apps framework**: Introduced the concept of EDSL "Apps" for building interactive data analysis workflows.
- **Mintlify documentation**: Migrated documentation to Mintlify format with improved navigation and styling.

### Improved
- **Performance optimizations**: Significant improvements to prompt rendering with detailed timing and profiling, render caching for agent prompts, increased cache sizes for template compilation, optimized hash computations with result caching in `Agent.__hash__`, and changed `InvigilatorBase.prompt_constructor` to use `@cached_property` to prevent unnecessary instance recreation.
- **Cost estimation performance**: Fixed prompts and cost estimation computation that was taking 300+ seconds for large jobs with many scenarios and questions.
- **Remote job polling**: Introduced dynamic and adaptive polling strategy that calculates intervals based on job complexity and progress, reducing unnecessary API calls for long jobs while ensuring quick detection for short jobs.
- **Proxy service support**: Added repeater proxy logic for Mistral, Azure, OpenRouter, and Together services with cache key computation on client side and prevention of duplicate file uploads.
- **FileStore GCS offloading**: Implemented automatic offloading of large file contents to Google Cloud Storage during push operations with automatic restoration when accessed, significantly reducing payload sizes.
- **Text file support**: Enhanced Anthropic model integration with text file decoding support for .txt, .json, and other text formats, with proper handling of images, PDFs, and clear warnings for unsupported file types.
- **Survey rule evaluation**: Improved safety and reliability of rule evaluation with proper string escaping using `json.dumps`, better error messages, and more robust survey navigation logic that skips unevaluable stop rules.

### Fixed
- **Jobs.pull() method**: Fixed incorrect logic in `Jobs.pull()` that was causing "Object not found" errors when pulling jobs.
- **Progress bar display**: Resolved issues with remote job progress bar display.
- **Agent traits persistence**: Fixed `traits_presentation_template` not persisting in serialization when set via setter after agent construction.
- **Grok-4 model calls**: Fixed parameter compatibility by filtering unsupported parameters (`presence_penalty`, `frequency_penalty`) for grok-4 model on xai service.
- **Conversation module**: Various fixes to the Conversation module functionality.
- **Duplicate hash handling**: Refactored index tracking to use `_position_index` attribute directly on objects instead of hash-based dictionaries, fixing issues with duplicate hashes.

### Changed
- **Jobs metadata**: Added `nr_questions` property to Jobs class, computing total questions to be executed (interviews × survey questions).
- **Notebook imports**: Updated notebook import mechanisms for better compatibility.

## [1.0.4] - 2025-08-29
### Added
- **Firecrawl Integration**: Complete web scraping capabilities with new FirecrawlScenario class. Enables scraping, crawling, searching, and structured data extraction from websites, returning results as EDSL Scenario and ScenarioList objects for seamless integration with surveys and analysis workflows.

### Improved
- **AgentList Enhancements**: Enhanced agent creation with CSV codebook support and improved `from_results()` method allowing users to specify which questions and answers become agent traits.
- **ScenarioList Functionality**: Added data manipulation methods including `fillna()` for handling missing values and `transform_by_key()` for reshaping scenario data structures.
- **Model Services**: Improved model availability system to show all compatible services per model rather than just preferred ones, and fixed Azure integration for local usage.
- **User Experience**: Enhanced Jupyter notebook login with rich UI components and improved environment variable handling.

### Fixed
- **Agent Generation**: Resolved duplicate agent creation bug in `Results.to_agent_list()` when name fields were present.

## [1.0.2] - 2025-08-20
### Added
- **AgentList.from_source()**: Unified method for creating agents from various data sources with optional `instructions` parameter.
- **AgentList.add_instructions()**: Method to apply instructions to all agents in an existing list.
- **Widget infrastructure**: Added support for interactive widgets including ResultsInspector and ResultInspector.
- **Local extension testing**: Support for testing extensions locally using `extension.local` syntax.
- **Remote caching**: Universal cache integration for improved performance with remote cache fetching when local cache misses occur.
- **OpenAI reasoning models**: Added standardized list of reasoning models including new GPT-5 class models with proper temperature handling.

### Improved  
- **Multiple choice validation**: Enhanced case-insensitive matching for capitalized responses (e.g., "Grapefruit" now matches "grapefruit").
- **Agent combination**: Fixed `+` operator to properly preserve `name` and `traits_presentation_template` from both agents with conflict warnings.
- **Cache consistency**: Improved cache key generation by sorting file hashes to prevent missed cache hits due to file order differences.
- **Google services**: Full asynchronous support using `client.aio` for better performance and concurrency.
- **Model availability**: Enhanced `Model.available()` with better type annotations and archive management.
- **Numpy compatibility**: Support for both numpy 1.x and 2.x versions (`>=1.22,<3`).

### Changed
- **Results refactoring**: Broke down enormous Results and Result classes into smaller helper classes for better maintainability.
- **Agent and Scenario refactoring**: Improved code organization and structure.
- **OpenAI API**: Replaced deprecated `max_tokens` parameter with `max_completion_tokens` for reasoning models.
- **Job status polling**: Increased default refresh rate from 1 to 3 seconds to reduce polling frequency.

### Fixed
- **Jinja2 template errors**: Fixed crashes when loading agents with template syntax patterns like `{#`, `{{`, `{%` in their data.
- **NaN handling**: Replaced NaN values with `None` in scenarios and question options for proper JSON serialization.
- **Double display issue**: Fixed `show_prompts()` displaying content twice in REPL/notebook environments.
- **Piping bugs**: Various fixes for data piping and processing issues.

## [1.0.1] - 2025-07-21
### Added
- **Job chaining**: Delayed execution of jobs to build longer chains with dependency management. Jobs can now store other jobs they depend on and execute those first.
- **QuestionCompute**: New question type that renders Jinja2 templates directly without LLM processing, with automatic numeric conversion and access to prior question answers.
- **Template validation**: Added syntax validation for survey scenarios to ensure correct usage of `{{scenario.field}}` references.
- **Ordered sampling**: Support for ordered sampling in data collection.
- **Extensions service framework**: New framework for creating EDSL-based web services with decorators like `@edsl_service`, `@input_param`, and `@output_schema`. Includes `pip install edsl[services]` for optional FastAPI dependencies.

### Improved
- **PDF handling**: Fixed issues with Anthropic & OpenAI not working properly with PDFs.
- **Nested scenario options**: Fixed piping issues with nested scenario options and QuestionNumerical parameters.
- **Agent handling**: Better support for name fields in AgentList.from_scenario_list.
- **Results association**: Jobs now properly append associated results after post-run commands, maintaining Results objects even after dataset operations like `select()`.
- **Public object search**: Updated list endpoint to allow users to search public objects.
- **Agent display**: Fixed display issues for agents with no traits.

### Changed
- **Extension gateway**: Replaced static `EDSL_EXTENSION_GATEWAY_URL` configuration with dynamic `get_extension_gateway_url()` method.
- **Service deployment**: Added comprehensive service framework with examples and documentation for creating web services without FastAPI knowledge.

### Fixed
- **Answer validation**: Fixed template context in InvigilatorFunctional to include prior question answers.
- **Scenario references**: Resolved issue with jobs involving scenarios accessing the scenario.target variable correctly.
- **Display formatting**: Various improvements to result comparison and agent display.

## [1.0.0] - 2025-06-28
### Major Release
- **Version 1.0.0**: First major stable release of EDSL, marking production readiness and API stability.

### Added
- **Auto-update mechanism**: Automatic version checking on package import with `check_for_updates()` function. New CLI command `edsl check-updates` to manually check for available updates.
- **ScenarioList offload method**: New method to offload scenario lists for improved memory management.
- **Dataset unique method**: Added method to get unique values from datasets.

### Improved
- **Error messaging**: Enhanced messaging for insufficient funds failures, properly retrieving failure reasons from the correct location.
- **API key handling**: Better support for remote inference with improved API key checks and conditional logic for remote configurations.
- **Survey flow testing**: Added comprehensive testing for survey flow functionality.
- **Report generation**: Enhanced report generation capabilities.

### Fixed
- **Google Docs integration**: Fixed bugs in scenario list generation from Google Docs sources.
- **Colab compatibility**: Patched error messages and improved handling in Google Colab environments.
- **Azure and OpenAI services**: Improved error handling to prevent failures when environment variables are missing.

## [0.1.62] - 2025-06-20
### Added
- Service payments functionality for handling payments through the platform.
- `get_profile()` method in Coop class to retrieve authenticated user's profile information including username and email.
- Answer validation tracking in Results with new columns `validated.{question_name}_validated` to track which answers passed validation.

### Improved
- ScenarioList now functions as a standard list with improved method compatibility.
- Support for pulling Jobs stored in Google Cloud Storage (new format since ORM migration).
- Enhanced object patch method with proper alias handling and format detection.
- List methods adapted to work with new ORM setup.

### Fixed
- Fixed typo in `Jobs.humanize()` that was causing SyntaxWarning.
- Fixed issue #2027 related to scenario handling.
- Removed stray print statements from the codebase.
- Updated `.pull()` method implementation for questions.

## [0.1.61] - 2025-06-11
### Added
- Linear scale questions now accept label responses in addition to numeric values. Models can return labels like "I love it" which are intelligently matched to the corresponding numeric value with support for exact, partial, and contextual matching.
- Prolific integration for managing studies directly from EDSL. Project endpoints return Prolific data when applicable.
- Proxy keys feature allows creating encrypted keys with usage limits that can be safely shared with third parties.
- Enhanced pull/push methods with alias-based retrieval support and new Google Cloud Storage format.
- Agent list tools for more efficient list operations.
- Support for scenarios in humanize feature.

### Changed
- Increased maximum concurrent tasks to 1000 for improved performance at scale.
- Enhanced object retrieval with format detection (new/old) and legacy format fallback.
- Simplified error object handling with single parameter approach.

### Fixed
- Fixed pull method to work correctly with aliases.
- Resolved Google Colab environment compatibility issues.
- Fixed issues #1989, #1990, and #1921.

## [0.1.60] - 2025-05-21
### Added
- Support for the OpenAI response API has been added. Job responses now have access to model reasoning summaries.
- Example notebook for the new functionality: https://www.expectedparrot.com/content/arulm/getting-reasoning-summaries-from-thinking-models

## [0.1.59] - 2025-05-15
### Added
- Added a drop method to the Agent class for removing specific fields, and updated the to_dict method to optionally include all fields. [1] [2]
- Enhanced the AgentList class with methods to set instructions and traits presentation templates for all agents, and added a drop method to remove fields across the list. [1] [2]
- Updated the to_dataset method in AgentList to include traits_presentation_template in the agent_parameters when traits_only is set to False. 
### Fixed
- Fix error in computing the remote inference cache key for files.
- Fix timeout issues when running jobs with videos.

## [0.1.58] - 2025-05-02
### Added
- Improvements to the job status table to include more details on exceptions and costs.

## [0.1.57] - 2025-04-29


## [0.1.56] - 2025-04-26
### Added
- Video file handlers: `Scenario` objects can now be videos (MP4 and WebM). Example: https://www.expectedparrot.com/content/RobinHorton/video-scenarios-notebook

- `Results` objects now include separate fields for input tokens, output tokens, input tokens cost, output tokens cost and total cost for each `Result`. These fields all have the `raw_model_response` prefix. 

- `Jobs` method `estimate_job_cost()` now also includes estimated input tokens, output tokens, input tokens cost, output tokens cost and total cost for each model, and credits to be placed on hold while the job is running.

- New documentation page on estimating and tracking costs: https://docs.expectedparrot.com/en/latest/costs.html


## [0.1.55] - 2025-04-23
### Added
- Method `get_uuid()` retrieves the Coop UUID for the relevant object, if it exists.

- Method `list()` retrieves details of objects of the relevant type that you have posted to Coop. By default, it returns information about the 10 most recently created objects. Optional parameters:

* `page=` specifies the pagination (e.g., `page=2` will return the next 10 objects) 
* `page_size=` specifies the number of objects to return (10 by default, and up to 100)
* `search_query` returns objects based on the description (if any)

The `list()` method is available for all EDSL object types (`Agent`, `Scenario`, `Jobs`, `Results`, `Notebook`, etc.), as well as the `Coop` client object. For example, `Results.list()` will return details on the 10 most recent results and `Coop().list(page_size=5)` will return details on the 5 most recent objects of any type.

- Method `fetch()` can be combined with the `list()` method to retrieve objects of the relevant type that you have posted to Coop. By default, it returns the 10 most recently created objects. For example: `Results.list().fetch()` will return the 10 most recently created results. The `fetch()` method is available for all EDSL object types (`Agent`, `Scenario`, `Jobs`, `Results`, `Notebook`, etc.), and the `Coop` client object.

- Method `fetch_results()` is a special method of `Jobs` objects that can be combined with the `list()` method to retrieve results of your jobs. For example: `results = Jobs.list(page_size=2).fetch_results()` will retrieve the results for your 2 most recent jobs.



## [0.1.54] - 2025-04-11
### Deprecated
- Methods for auto-generating `ScenarioList` objects from different file types are now available with a single syntax: `ScenarioSource.from_source()`. For example, `sl = ScenarioSource.from_source('csv', 'my_file.csv')` is equivalent to `sl = ScenarioList.from_csv('my_file.csv')`.


## [0.1.53] - 2025-04-04
### Changed
- Improvements to the Job Status table and Exceptions Report.

- Improved logic for computing image token usage approximation.


## [0.1.52] - 2025-04-02
### Changed
- Improvements to Exceptions Report code for reproducing errors.


## [0.1.51] - 2025-03-25
### Changed
- Improvements to answer validation tests.


## [0.1.50] - 2025-03-25
### Changed
- Modified `ScenarioList.from_directory()` to wrap files in `Scenario` objects.


## [0.1.49] - 2025-03-24
### Added
- New optional parameter for `QuestionList`: `min_list_items` allows you to specify the minimum number of items that must be returned in the answer formatted as a list. This complements existing optional parameter `max_list_items`. Example: https://docs.expectedparrot.com/en/latest/questions.html#questionlist-class 

### Changed
- Updated default prompt instructions for `QuestionRank`.

- Improvements to `ScenarioList.from_csv()` to handle non-UTF-8 encoding.

- Improvements to exceptions messages.


## [0.1.48] - 2025-03-12
### Added
- Codebook support for `AgentList` objects. This facilitates creation of agents based on existing survey data, using a codebook for questions and responses. 

## [0.1.47] - 2025-03-06
### Added
- `Results` method `spot_issues()` runs a survey to spot issues and suggest revised versions of any prompts that did not generate responses in your original survey (i.e., any user/system prompts where your results show a null answer and raw model response). You can optionally pass a list of models to use to run the meta-survey instead of the default model. See details on the meta-questions that are used and how it works: https://www.expectedparrot.com/content/RobinHorton/spot-issues-notebook. 

- When you post an object to Coop with the `push()` method you can optionally pass a `description`, a convenient `alias` for the Coop URL that is created and a `visiblity` setting (*public*, *private* or *unlisted* by default). An alias Coop URL is now displayed in the object details that are returned when the object is created. You can then use the `alias_url` to retrieve or modify the object in lieu of the `uuid`. See examples in the [Coop section](https://docs.expectedparrot.com/en/latest/coop.html).

- `Scenario` objects can be reference with the `scenario.` prefix, e.g., "Do you enjoy {{ scenario.activity }}?" (previously "Do you enjoy {{ activity }}?") to standardize syntax with other objects, e.g., when referencing `agent.` fields in the same way, or when piping `answer.` and `question.` fields. 


## [0.1.46] - 2025-03-01
### Added
- A universal remote cache (URC) is available for retrieving responses to any questions that have been run at the Expected Parrot server. If you re-run a question that anyone has run before, you can retrieve that response at no cost to you. This cache is available for all jobs run remotely by default, and new responses are automatically added to it. If you want to draw fresh responses you can use `run(fresh=True)`. If you draw a fresh response for a question that has already been run, the new response is also added to the URC with an iteration index. The URC is not available for jobs run locally. See the [remote cache](https://docs.expectedparrot.com/en/latest/remote_caching.html) section for details and FAQ.

- `ScenarioList` methods for concatenating and collapsing scenarios in a scenario list:

* `concatenate()` can be used to concatenate specified fields into a single string field

* `concatenate_to_list()` can be used to concatenate specified fields into a single list field 

* `concatenate_to_set()` can be used to concatenate specified fields into a single set field 

* `collapse()` can be used to collapse a scenario list by grouping on all fields except a specified field

See [examples](https://docs.expectedparrot.com/en/latest/scenarios.html#combining-scenarios).

- `ScenarioList` method `from_sqlite()` can be used to create a scenario list from a SQLite database.

### Fixed
- Bug causing some tokens generated to be omitted from results when skip logic was applied.


## [0.1.45] - 2025-02-27
### Added
- `ScenarioList` method `from_dta()` creates a scenario list from a Stata file.

- `Results` method `flatten()` will flatten a field of dictionaries into separate fields. It takes a list of the fields to flatten and a boolean indicator whether to preserve the original fields in the new `Results` object that is returned. [See example](https://docs.expectedparrot.com/en/latest/results.html#flattening-resuls).

- `Results` method `report()` generates a report of selected columns in markdown by iterating through the rows, presented as observations. You can optionally pass headers, a divider and a limit on the number of observations to include. It can be useful if you want to display some sample part of larger results in a working notebook you are sharing. [See example](https://docs.expectedparrot.com/en/latest/results.html#generating-a-report).

- `Survey` method `show_flow()` can now also be called on a `Jobs` object, and will show any scenarios and/or agent traits that that you have added to questions. [See examples](https://docs.expectedparrot.com/en/latest/docs/surveys.html#show-flow).



## [0.1.44] - 2025-02-14
### Added
- Xai models are now available. If you have your own key, you can add it to your Keys page at your Coop account or add `XAI_API_KEY=<your_key_here>` to your `.env` file.

- `Survey` method `humanize()` will create a web-based version of your survey to share with humans. Responses are automatically added to a `Results` object that you can access at your account. *This feature is live but in development.*  


## [0.1.43] - 2025-02-11 
### Added
- You can now use your own keys from service providers to run jobs remotely at the Expected Parrot server, and store them at the [Keys](https://www.expectedparrot.com/home/keys) page of your [Coop account](https://www.expectedparrot.com/login) (in lieu of your `.env` file). You can also grant access to other users (without sharing the keys directly), set limits on their usage and set RPM/TPM limits.

- You can run a remote survey in the background (and then continue working or not) by calling `run(background=True)`. You can check the status of the job at any time by (1) viewing the progress bar page (the link is returned while your job is running), (2) calling `results.fetch()` (which will return a status update every 1.0 seconds or the `polling_interval` that you specify, or the completed results) or (3) calling the results as usual, e.g., `results.columns`. Additional planned features: request email notification when your job is completed. See an [example](https://docs.expectedparrot.com/en/latest/run_background.html).

- Method `ScenarioList.from_pdf_to_image(<filename>)` generates a scenario for each page of a pdf converted into a jpeg (to use as an image instead of converting to text). Companion method `Scenario.from_pdf_to_image(<filename>)` generates a key/value for each page within the same scenario object to allow you to use multiple images at the same time. See a [notebook of examples](https://www.expectedparrot.com/content/ea777fab-9cb1-4738-8fa3-bbdef20ed60d).

- You can now pull an object from Coop using its alias. Alias routes were previously of the form expectedparrot.com/<owner_username>/<alias>, They are now of the form expectedparrot.com/content/<owner_username>/<alias>.

- You can now see Mermaid diagrams and inline math in Coop notebooks.

### Fixed
- Improved methods and moved tasks to background to prevent some timeout errors.

- Upgrated connection for Anthropic models.

- Fixed a bug preventing iterations on remote inference.


## [0.1.42] - 2025-01-24
### Added
- DeepSeek models are now available (e.g., try `Model("deepseek-reasoner")`). If you have your own key, you can add it to your Keys page at your Coop account or add `DEEPSEEK_API_KEY=<your_key_here>` to your `.env` file.

- The name of the inference service is now included in the `Model` parameters and `Results` objects. This can be useful when the same model is provided by multiple services.

- The model pricing page at Coop shows daily test results for available models: https://www.expectedparrot.com/home/pricing. The same information can also be returned by calling the method `Model.check_working_models()`. Check the models for a particular service provider by passing the name of the service: `Model.check_working_models(service="google")`.

### Changed
- Default size limits on question texts have been removed.


## [0.1.41] - 2025-01-19
### Changed
- Modified default RPM to avoid timeout issues.


## [0.1.40] - 2025-01-15
### Added
- Question type `QuestionDict` returns a response as a dictionary with specified keys and (optionally) specified value types and descriptions. Details: https://docs.expectedparrot.com/en/latest/questions.html#questiodict-class

### Changed
- Results of jobs run remotely are no longer automatically synced to your local cache. Now, a new cache for results is automatically generated and attached to a results object; you can access it by calling `results.cache`. Results now also include the following fields for the associated cache: `cache_keys.<question_name>_cache_key` (the unique identifier for a cache entry) and `cache_used.<question_name>_cache_used` (an indicator whether the default cache was used to provide the response--this is either your local cache or remote cache, or a cache that was passed to the `run` method, if used instead of local or remote).

- Improvements to the web-based progress bar for remote jobs.

### Fixed
- Occasional timeout issue should be fixed by modifications to caching noted above.


## [0.1.39] - 2025-01-08
### Added
- Question type `QuestionMatrix`. Details: https://docs.expectedparrot.com/en/latest/questions.html#questionmatrix-class

- A `join()` method for objects. 

- `FileStore` method `create_link()` embeds a file in the HTML of a notebook and generates a download link for it. Examples: https://docs.expectedparrot.com/en/latest/filestore.html

### Changed
- Exceptions report is displayed as a clickable link.

- Improvements to table display of results returned by `select()` method.

- Improvements to status messages displayed in a table log when a job is running.

- `Model.available()` now uses Coop by default (all models available with remote inference are returned). If remote inference is not activated then only models available locally are returned (based on stored personal API keys).

### Fixed
- Progress bar shows total interviews instead of total unique interviews (iterations may be >1).


## [0.1.38] - 2024-11-26
### Added
- `Results` are now automatically displayed in a scrollable table when you call `select()` on them. You can also call `table().long()` to display results in a long-view table. This replaces the need to call `print(format="rich")`. See examples in the starter tutorial.

### Changed
- The progress bar is now web-based and a link to view it in a new tab is automatically returned when you call the `run()` method on a survey (`progress_bar=True` by default). See examples in the starter tutorial.

### Fixed
- Results were automatically appending cache; this was removed.


## [0.1.37] - 2024-11-14
### Added
- EDSL Authentication Token:  If you attempt to run a survey remotely without having stored your EXPECTED_PARROT_API_KEY, a message will appear providing a Coop login link. Clicking this link and logging in will automatically store your key in your *.env* file.

### Changed
- The `AgentList` method `from_csv()` now allows you to (optionally) automatically specify the `name` parameters for agents by including a column "name" in the CSV. Other columns are (still) passed as agent `traits`. See an example: https://docs.expectedparrot.com/en/latest/agents.html#from-a-csv-file

- The `Job` method `run()` now takes a parameter `remote_inference_results_visibility` to set the visibility of results of jobs that are being run remotely. The allowed visibility settings are `public`, `private` and `unlisted` (the default setting is unlisted). This parameter has the same effect as passing the parameter `visibility` to the `push()` and `patch()` methods for posting and updating objects at the Coop. For example, these commands have the same effect when remote inference activated:

```
Survey.example().run() 
```
```
Survey.example().run(remote_inference_visibility="unlisted")
```

### Fixed
- Bug in using f-strings and scenarios at once. Example usage: https://docs.expectedparrot.com/en/latest/scenarios.html#using-f-strings-with-scenarios

- Bug in optional question parameters `answering_instructions` and `question_presentation`, which can be used to modify user prompts separately from modifying question texts. Example usage: https://docs.expectedparrot.com/en/latest/questions.html#optional-question-parameters


## [0.1.36] - 2024-10-28
### Added
- Method `show_prompts()` can be called on a `Survey` to display the user prompt and system prompt. This is in addition to the existing method `prompts()` that is called on a `Job` which will return the prompts and additional information about the questions, agents, models and estimated costs. Learn more: https://docs.expectedparrot.com/en/latest/prompts.html

- Documentation on storing API keys as "secrets" for using EDSL in Colab.

### Changed
- `Conversation` module works with multiple models at once.

- Improved features for adding new models.


## [0.1.35] - 2024-10-17
### Fixed
- Access to Open AI o1 models


## [0.1.34] - 2024-10-15
### Added
- Survey Builder is a new interface for creating and launching hybrid human-AI surveys. It is fully integrated with EDSL and Coop. Get access by activating beta features from your Coop account profile page. Learn more: https://docs.expectedparrot.com/en/latest/survey_builder.html

- `Jobs` method `show_prompts()` returns a table showing the user and system prompts that will be used with a survey, together with information about the agent and model and estimated cost for each interview. `Jobs` method `prompts` returns the information in a dataset.

- `Scenario` objects can contain multiple images to be presented to a model at once (works with Google models).

### Fixed
- Bug in piping a `ScenarioList` containing multiple lists of `question_options` to use with questions.


## [0.1.33] - 2024-09-26
### Added 

- Optional parameters for `Question` objects:
    - `include_comment = False` prevents a `comment` field from being added to a question (default is `True`: all question types other than free text automatically include a field for the model to comment on its answer, unless this parameter is passed) 
    - `use_code = True` modifies user prompts for question types that take `question_options` to instruct the model to return the integer code for an option instead of the option value (default is `False`)
    - `answering_instructions` and `question_presentation` allow you to control exact prompt language and separate instructions for the presentation of a question
    - `permissive = True` turns off enforcement of question constraints (e.g., if min/max selections for a checkbox question have been specified, you can set `permissive = True` to allow responses that contain fewer or greater selections) (default is `False`)

- Methods for `Question` objects:
    - `loop()` generates a list of versions of a question for a `ScenarioList` that is passed to it. Questions are constructed with a `{{ placeholder }}` for a scenario as usual, but each scenario value is added to the question when it is created instead of when a survey is run (which is done with the `by()` method). Survey results for looped questions include fields for each unique question but no `scenario` field. See examples: https://docs.expectedparrot.com/en/latest/starter_tutorial.html#adding-scenarios-using-the-loop-method and https://docs.expectedparrot.com/en/latest/scenarios.html#looping 

- Methods for `ScenarioList` objects:
    - `unpivot()` expands a scenario list by specified identifiers
    - `pivot()` undoes `unpivot()`, collapsing scenarios by identifiers
    - `give_valid_names()` generates valid Pythonic identifiers for scenario keys
    - `group_by()` groups scenarios by identifiers or applies a function to the values of the specified variables
    - `from_wikipedia_table()` converts a Wikipedia table into a scenario list. See examples: https://docs.expectedparrot.com/en/latest/notebooks/scenario_list_wikipedia.html
    - `to_docx()` exports scenario lists as structured Docx documents

- Optional parameters for `Model` objects: 
    - `raise_validation_errors = False` causes exceptions to only be raised (interrupting survey execution) when a model returns nothing at all (default: `raise_validation_errors = True`)
    - `print_exceptions = False` causes exceptions to not be printed at all (default: `print_exceptions = True`)

- Columns in `Results` for monitoring token usage:
    - `generated_tokens` shows the tokens that were generated by the model
    - `raw_model_response.<question_name>_cost` shows the cost of the result for the question, applying the token quanities & prices
    - `raw_model_response.<question_name>_one_usd_buys` shows the number of results for the question that 1USD will buy
    - `raw_model_response.<question_name>_raw_model_response` shows the raw response for the question

- Methods for `Results` objects:
    - `tree()` displays a nested tree for specified components
    - `generate_html()` and `save_html()` generate and save HTML code for displaying results

### Changed
- General improvements to exceptions reports. 

- General improvements to the progress bar: `survey.run(progress_bar=True)`

- Question validation methods no longer use JSON. This will eliminate exceptions relating to JSON errors previously common to certain models.

- Base agent instructions template is not added to a job if no agent is used with a survey (reducing tokens).

- The `select()` method (for `Results` and `ScenarioList`) now allows partial match on key names to save typing.

### Fixed
- Bug in enforcement of token/rate limits.

- Bug in generation of exceptions report that excluded agent information.


## [0.1.32] - 2024-08-19
### Added
- Models: AWS Bedrock & Azure

- Question: New method `loop()` allows you to create versions of questions when you are constructing a survey. It takes a `ScenarioList()` as a parameter and returns a list of `Question` objects.

### Fixed
- Bug in `Survey` question piping prevented you from adding questions after piping.


## [0.1.31] - 2024-08-15

- `ScenarioList.from_sqlite` allows you to create a list of scenarios from a SQLite table.

- Added LaTeX support to SQL outputs and ability to write to files: `Results.print(format="latex", filename="example.tex")`

- Options that we think of as "terminal", such as `sql()`, `print()`, `html()`, etc., now take a `tee` boolean that causes them to return `self`. This is useful for chaining, e.g., if you run `print(format = "rich", tee = True)` it will return `self`, which allows you do also run `print(format = "rich", tee = True).print(format = "latex", filename = "example.tex")`.


## [0.1.30] - 2024-07-28
### Added
- Ability to create a `Scenario` for `question_options`. Example:
```
from edsl import QuestionMultipleChoice, Scenario

q = QuestionMultipleChoice(
    question_name = "capital_of_france",
    question_text = "What is the capital of France?", 
    question_options = "{{question_options}}"
)

s = Scenario({'question_options': ['Paris', 'London', 'Berlin', 'Madrid']})

results = q.by(s).run()
```


## [0.1.29] - 2024-07-21
### Added
- Prompts visibility: Call `prompts()` on a `Jobs` object for a survey to inspect the prompts that will be used in a survey before running it. For example:
```
from edsl import Model, Survey
j = Survey.example().by(Model()) 
j.prompts().print(format="rich")
```

- Piping: Use agent traits and components of questions (question_text, answer, etc.) as inputs to other questions in a survey (e.g., `question_text = "What is your last name, {{ agent.first_name }}?"` or `question_text = "Name some examples of {{ prior_q.answer }}"` or `question_options = ["{{ prior_q.answer[0]}}", "{{ prior_q.answer[1] }}"]`). Examples: https://docs.expectedparrot.com/en/latest/surveys.html#id2

- Agent traits: Call agent traits directly (e.g., `Agent.example().age` will return `22`).

### Fixed
- A bug in piping to allow you to pipe an `answer` into `question_options`. Examples: https://docs.expectedparrot.com/en/latest/surveys.html#id2


## [0.1.28] - 2024-07-09
### Added
- Method `add_columns()` allows you to add columns to `Results`.

- Class `ModelList` allows you to create a list of `Model` objects, similar to `ScenarioList` and `AgentList`.

### Changed
### Fixed
### Deprecated
### Removed


## [0.1.27] - 2024-06-28
### Added
- `Conjure` module allows you to import existing survey data and reconstruct it as EDSL objects. 
See details on methods `to_survey()`, `to_results()`, `to_agent_list()` and renaming/modifying objects: https://docs.expectedparrot.com/en/latest/conjure.html

### Changed
- Method `rename()` allows you to rename questions, agents, scenarios, results.

### Fixed
- New language models from OpenAI, Anthropic, Google will be added automatically when they are released by the platforms.


## [0.1.26] - 2024-06-10
### Fixed
- Removed an errant break point in language models module.


## [0.1.25] - 2024-06-10
### Added
- `Scenario.rename()` allows you to rename fields of a scenario.

- `Scenario.chunk()` allows you to split a field into chunks of a given size based on `num_word` or `num_lines`, creating a `ScenarioList`.

- `Scenario.from_html()` turns the contents of a website into a scenario.

- `Scenario.from_image()` creates an image scenario to use with a vision model (e.g., GPT-4o).

- `ScenarioList.sample()` allows you to take a sample from a scenario list.

- `ScenarioList.tally()` allows you to tally fields in scenarios.

- `ScenarioList.expand()` allows you to expand a scenario by a field in it, e.g., if a scenario field contains a list the method can be used to break it into separate scenarios.

- `ScenarioList.mutate()` allows you to add a key/value to each scenario.

- `ScenarioList.order_by()` allows you to order the scenarios.

- `ScenarioList.filter()` allows you to filter the scenarios based on a logical expression.

- `ScenarioList.from_list()` allows you to create a ScenarioList from a list of values and specified key.

- `ScenarioList.add_list()` allows you to use a list to add values to individual scenarios.

- `ScenarioList.add_value()` allows you to add a value to all the scenarios.

- `ScenarioList.to_dict()` allows you to turn a ScenarioList into a dictionary.

- `ScenarioList.from_dict()` allows you to create a ScenarioList from a dictionary.

- `Results.drop()` complements `Results.select()` for identifying the components that you want to print in a table. 

- `ScenarioList.drop()` similarly complements `ScenarioList.select()`.

### Changed
- Improvements to exceptions reports: Survey run exceptions now include the relevant job components and are optionally displayed in an html report.


## [0.1.24] - 2024-05-28
### Added 
- We started a blog! https://blog.expectedparrot.com

- `Agent`/`AgentList` method `remove_trait(<trait_key>)` allows you to remove a trait by name. This can be useful for comparing combinations of traits.

- `Agent`/`AgentList` method `translate_traits(<codebook_dict>)` allows you to modify traits based on a codebook passed as dictionary. Example:
```
agent = Agent(traits = {"age": 45, "hair": 1, "height": 5.5})
agent.translate_traits({"hair": {1:"brown"}})
```
This will return: `Agent(traits = {'age': 10, 'hair': 'brown', 'height': 5.5})`

- `AgentList` method `get_codebook(<filename>)` returns the codebook for a CSV file.

- `AgentList` method `from_csv(<filename>)` loads an `AgentList` from a CSV file with the column names as `traits` keys. Note that the CSV column names must be valid Python identifiers (e.g., `current_age` and not `current age`).

- `Results` method `to_scenario_list()` allows you to turn any components of results into a list of scenarios to use with other questions. A default parameter `remove_prefixes=True` will remove the results component prefixes `agent.`, `answer.`, `comment.`, etc., so that you don't have to modify placeholder names for the new scenarios. Example: https://docs.expectedparrot.com/en/latest/scenarios.html#turning-results-into-scenarios

- `ScenarioList` method `to_agent_list()` converts a `ScenarioList` into an `AgentList`. 

- `ScenarioList` method `from_pdf(<filename>)` allows you to import a PDF and automatically turn the pages into a list of scenarios. Example: https://docs.expectedparrot.com/en/latest/scenarios.html#turning-pdf-pages-into-scenarios

- `ScenarioList` method `from_csv(<filename>)` allows you to import a CSV and automatically turn the rows into a list of scenarios. 

- `ScenarioList` method `from_pandas(<dataframe>)` allows you to import a pandas dataframe and automatically turn the rows into a list of scenarios. 

- `Scenario` method `from_image(<image_path>)` creates a scenario with a base64 encoding of an image. The scenario is formatted as follows: `"file_path": <filname / url>, "encoded_image": <generated_encoding>`
Note that you need to use a vision model (e.g., `model = Model('gpt-4o')`) and you do *not* need to add a `{{ placeholder }}` for the scenario (for now--this might change!).
Example:
```
from edsl.questions import QuestionFreeText
from edsl import Scenario, Model

model = Model('gpt-4o')

scenario = Scenario.from_image('general_survey.png') # Image from this notebook: https://docs.expectedparrot.com/en/latest/notebooks/data_labeling_agent.html 
# scenario

q = QuestionFreeText(
    question_name = "example",
    question_text = "What is this image showing?" # We do not need a {{ placeholder }} for this kind of scenario
)

results = q.by(scenario).by(model).run(cache=False)

results.select("example").print(format="rich")
```
Returns:
```
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ answer                                                                                                          ┃
┃ .example                                                                                                        ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ This image is a flowchart showing the process of creating and administering a survey for data labeling tasks.   │
│ The steps include importing data, creating data labeling tasks as questions about the data, combining the       │
│ questions into a survey, inserting the data as scenarios of the questions, and administering the same survey to │
│ all agents.                                                                                                     │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

### Changed
- `Question` and `Survey` method `html()` generates an improved html page representation of the object. You can optionally specify the filename and css. See default css: https://github.com/expectedparrot/edsl/blob/9d981fa25a0dd83e6cca4d17bcb9316a3d452a64/edsl/surveys/SurveyExportMixin.py#L10

- `QuestionMultipleChoice` now takes numbers and lists as `question_options` (e.g., `question_options = [[1,2,3], [4,5,6]]` is allowed). Previously options had to be a list of strings (i.e., `question_options = ['1','2','3']` is still allowed but not required). 

## [0.1.23] - 2024-05-18 
### Added 
- Optional parameter in `Results` method `to_list()` to flatten a list of lists (eg, responses to `QuestionList`): `results.to_list(flatten=True)`

### Fixed
- Erroneous error messages about adding rules to a survey.

## [0.1.22] - 2024-05-14
### Added
- New `Survey` method to export a survey to file. Usage: `generated_code = survey.code("example.py")`

### Fixed
- A bug in `Survey` method `add_skip_logic()`

## [0.1.21] - 2024-05-13
### Added 
- New methods for adding, sampling and shuffling `Results` objects: 
   `dup_results = results + results`
   `results.shuffle()`
   `results.sample(n=5)`

### Changed
- Optional parameter `survey.run(cache=False)` if you do not want to access any cached results in running a survey.

- Instructions passed to an agent at creation are now a column of results: `agent_instruction`

## [0.1.20] - 2024-05-09
### Added 
- <b>Methods for setting session caches</b>
New function `set_session_cache` will set the cache for a session:

```
from edsl import Cache, set_session_cache
set_session_cache(Cache())
```
The cache can be set to a specific cache object, or it can be set to a dictionary or SQLite3Dict object:
```
from edsl import Cache, set_session_cache
from edsl.data import SQLiteDict
set_session_cache(Cache(data = SQLiteDict("example.db")))
# or
set_session_cache(Cache(data = {}))
```
The `unset_session_cache` function is used to unset the cache for a session:
```
from edsl import unset_session_cache
unset_session_cache()
```
This will unset the cache for the current session, and you will need to pass the cache object to the run method during the session.

Details: https://docs.expectedparrot.com/en/latest/data.html#setting-a-session-cache

### Changed
- <b>Answer comments are now a separate component of results</b>
The "comment" field that is automatically added to each question (other than free text) is now stored in `Results` as `comment.<question_name>`. Prior to this change, the comment for each question was stored as `answer.<question_name>_comment`, i.e., if you ran `results.columns` the list of columns would include `answer.<question_name>` and `answer.<question_name>_comment` for each question. With this change, the columns will now be `answer.<question_name>` and `comment.<question_name>_comment`. This change is meant to make it easier to select only the answers, e.g., running `results.select('answer.*').print()` will no longer also include all the comments, which you may not want to display.
(The purpose of the comments field is to allow the model to add any information about its response to a question, which can help avoid problems with JSON formatting when the model does not want to return <i>just</i> the properly formatted response.)

- <b>Exceptions</b>
We modified exception messages. If your survey run generates exceptions, run `results.show_exceptions()` to print them in a table.

### Fixed
- A package that was missing for working with Anthropic models.

## [0.1.19] - 2024-05-03
### Added
- `Results` objects now include columns for question components. Call the `.columns` method on your results to see a list of all components. Run `results.select("question_type.*", "question_text.*", "question_options.*").print()` to see them.

- `Survey` objects now also have a `.to_csv()` method.

### Changed 
- Increased the maximum number of multiple choice answer options to 200 (previously 20) to facilitate large codebooks / data labels.

## [0.1.18] - 2024-05-01
### Fixed
- A bug in in `Survey.add_rule()` method that caused an additional question to be skipped when used to apply a skip rule.

## [0.1.17] - 2024-04-29
### Added
- <b>New models:</b> Run `Model.available()` to see a complete current list.

### Fixed
- A bug in json repair methods.

## [0.1.16] - 2024-04-11
### Added
- <b>New documentation:</b> https://docs.expectedparrot.com

- <b>Progress bar:</b> 
You can now pass `progress_bar=True` to the `run()` method to see a progress bar as your survey is running. Example:
```
from edsl import Survey 
results = Survey.example().run(progress_bar=True)

                            Job Status                             
                                                                   
  Statistic                                            Value       
 ───────────────────────────────────────────────────────────────── 
  Elapsed time                                         1.1 sec.    
  Total interviews requested                           1           
  Completed interviews                                 1           
  Percent complete                                     100 %       
  Average time per interview                           1.1 sec.    
  Task remaining                                       0           
  Estimated time remaining                             0.0 sec.    
  Model Queues                                                     
  gpt-4-1106-preview;TPM (k)=1200.0;RPM (k)=8.0                    
  Number question tasks waiting for capacity           0           
   new token usage                                                 
   prompt_tokens                                       0           
   completion_tokens                                   0           
   cost                                                $0.00000    
   cached token usage                                              
   prompt_tokens                                       104         
   completion_tokens                                   35          
   cost                                                $0.00209    
```

- <b>New language models</b>: 
We added new models from Anthropic and Databricks. To view a complete list of available models see <a href="https://docs.expectedparrot.com/en/latest/enums.html#edsl.enums.LanguageModelType">edsl.enums.LanguageModelType</a> or run:
```python
from edsl import Model
Model.available()
```
This will return:
```python
['claude-3-haiku-20240307', 
'claude-3-opus-20240229', 
'claude-3-sonnet-20240229', 
'dbrx-instruct', 
'gpt-3.5-turbo',
'gpt-4-1106-preview',
'gemini_pro',
'llama-2-13b-chat-hf',
'llama-2-70b-chat-hf',
'mixtral-8x7B-instruct-v0.1']
```
For instructions on specifying models to use with a survey see new documentation on <a href="https://docs.expectedparrot.com/en/latest/language_models.html">Language Models</a>.
<i>Let us know if there are other models that you would like us to add!</i>

### Changed
- <b>Cache:</b> 
We've improved user options for caching LLM calls. 

<i>Old method:</i>
Pass a `use_cache` boolean parameter to a `Model` object to specify whether to access cached results for the model when using it with a survey (i.e., add `use_cache=False` to generate new results, as the default value is True).

<i>How it works now:</i>
All results are (still) cached by default. To avoid using a cache (i.e., to generate fresh results), pass an empty `Cache` object to the `run()` method that will store everything in it. This can be useful if you want to isolate a set of results to share them independently of your other data. Example:
```
from edsl.data import Cache
c = Cache() # create an empty Cache object

from edsl.questions import QuestionFreeText
results = QuestionFreeText.example().run(cache = c) # pass it to the run method

c # inspect the new data in the cache
```
We can inspect the contents:
```python
Cache(data = {‘46d1b44cd30e42f0f08faaa7aa461d98’: CacheEntry(model=‘gpt-4-1106-preview’, parameters={‘temperature’: 0.5, ‘max_tokens’: 1000, ‘top_p’: 1, ‘frequency_penalty’: 0, ‘presence_penalty’: 0, ‘logprobs’: False, ‘top_logprobs’: 3}, system_prompt=‘You are answering questions as if you were a human. Do not break character. You are an agent with the following persona:\n{}’, user_prompt=‘You are being asked the following question: How are you?\nReturn a valid JSON formatted like this:\n{“answer”: “<put free text answer here>“}‘, output=’{“id”: “chatcmpl-9CGKXHZPuVcFXJoY7OEOETotJrN4o”, “choices”: [{“finish_reason”: “stop”, “index”: 0, “logprobs”: null, “message”: {“content”: “```json\\n{\\“answer\\“: \\“I\‘m doing well, thank you for asking! How can I assist you today?\\“}\\n```“, “role”: “assistant”, “function_call”: null, “tool_calls”: null}}], “created”: 1712709737, “model”: “gpt-4-1106-preview”, “object”: “chat.completion”, “system_fingerprint”: “fp_d6526cacfe”, “usage”: {“completion_tokens”: 26, “prompt_tokens”: 68, “total_tokens”: 94}}’, iteration=0, timestamp=1712709738)}, immediate_write=True, remote=False)
```
For more details see new documentation on <a href="https://docs.expectedparrot.com/en/latest/data.html">Caching LLM Calls</a>.

<i>Coming soon: Automatic remote caching options.</i>

- <b>API keys:</b> 
You will no longer be prompted to enter your API keys when running a session. We recommend storing your keys in a private `.env` file in order to avoid having to enter them at each session. Alternatively, you can still re-set your keys whenever you run a session. See instructions on setting up an `.env` file in our <a href="https://docs.expectedparrot.com/en/latest/starter_tutorial.html#part-1-using-api-keys-for-llms">Starter Tutorial</a>.

<i>The Expected Parrot API key is coming soon! It will let you access all models at once and come with automated remote caching of all results. If you would like to test it out, please let us know!</i>

- <b>Prompts:</b> 
We made it easier to modify the agent and question prompts that are sent to the models.
For more details see new documentation on <a href="https://docs.expectedparrot.com/en/latest/prompts.html">Prompts</a>.

### Deprecated
- `Model` attribute `use_cache` is now deprecated. See details above about how caching now works.

### Fixed
- `.run(n = ...)` now works and will run your survey with fresh results the specified number of times.

## [0.1.15] - 2024-03-09
### Fixed
- Various fixes and small improvements

## [0.1.14] - 2024-03-06
### Added
- The raw model response is now available in the `Results` object, accessed via "raw_model_response" keyword. 
There is one for each question. The key is the question_name + `_raw_response_model`
- The `.run(progress_bar = True)` returns a much more informative real-time view of job progress.

## [0.1.13] - 2024-03-01
### Added
- The `answer` component of the `Results` object is printed in a nicer format.

### Fixed
- `trait_name` descriptor was not working; it is now fixed.
- `QuestionList` is now working properly again

## [0.1.12] - 2024-02-12
### Added
- Results now provides a `.sql()` method that can be used to explore data in a SQL-like manner.
- Results now provides a `.ggplot()` method that can be used to create ggplot2 visualizations.
- Agent now admits an optional `name` argument that can be used to identify the Agent.

### Fixed
- Fixed various issues with visualizations. They should now work better.

## [0.1.11] - 2024-02-01
### Fixed
- Question options can now be 1 character long or more (down from 2 characters)
- Fixed a bug where prompts displayed were incorrect (prompts sent were correct)

## [0.1.9] - 2024-01-27
### Added
- Report functionalities are now part of the main package.

### Fixed
- Fixed a bug in the Results.print() function

### Removed
- The package no longer supports a report extras option.
- Fixed a bug in EndofSurvey

## [0.1.8] - 2024-01-26
### Fixed
- Better handling of async failures
- Fixed bug in survey logic

## [0.1.7] - 2024-01-25
### Fixed
- Improvements in async survey running
- Added logging

## [0.1.6] - 2024-01-24
### Fixed
- Improvements in async survey running

## [0.1.5] - 2024-01-23
### Fixed
- Improvements in async survey running

## [0.1.4] - 2024-01-22
### Added
- Support for several large language models
- Async survey running
- Asking for API keys before they are used

### Fixed
- Bugs in survey running
- Bugs in several question types 

### Removed
- Unused files
- Unused package dependencies

## [0.1.1] - 2023-12-24
### Added
- Changelog file

### Fixed
- Image display and description text in README.md

### Removed
- Unused files

## [0.1.0] - 2023-12-20
### Added
- Base feature
