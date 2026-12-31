# Empirica ideas for EDSL experiments on coopr

The intended architecture is a serializable EDSL experiment executed by coopr,
with optional browser presentation code. Experiment-specific Python is not needed.
JavaScript/CSS can customize how a decision is made, while the answer contract,
assignment, information release, transitions and settlement stay in EDSL data.

This note separates inspected capabilities from proposed work. Reviewed on
7 December 2026 against the local coopr checkout at `dec3c948e` and Empirica's
public main branch/documentation. Local coopr files were read, not modified.

## What to take from Empirica

Empirica distinguishes games, rounds, stages, participants, treatments and lobbies.
It combines asynchronous entry/exit with synchronized stages, and stage deadlines
allow progress when someone does not submit. Its treatment and lobby concepts
are useful organizing primitives for our experiment templates.
[Concepts](https://docs.empirica.ly/overview/concepts)

| Concept | EDSL implementation direction | Current position |
| --- | --- | --- |
| Stage lifecycle | Explicit transitions and settlement boundaries | Workflow dependencies, completion policies and state commands exist |
| Lobby and arrival | Serialized group-size, eligibility and timeout policies | Fixed rosters exist; admission/presence management remains work |
| Timed stages | Persisted server deadlines and explicit expiry actions | Implemented by the local live host with persisted deadlines and explicit timeout provenance; hosted coopr support remains work |
| Treatments | Named parameter sets plus a declared assignment unit and seed | Template parameters exist; batch allocation needs a full contract |
| Reactive participant interface | Authorized observations with revisions and a standard answer/action API | Local polling now supports recorded observation text beside stable forms; coopr integration and richer components remain work |
| Experimenter console | Inspect waiting groups, failed work, deadlines and state transitions | CLI/store evidence exists; a coopr console remains work |

Empirica's setup and round/stage lifecycle use server-side JavaScript callbacks.
We can retain the lifecycle concepts while representing rules as EDSL workflow
and shared-state definitions. [Lifecycle](https://docs.empirica.ly/overview/lifecycle)

The inspected source also provides participant hooks for game, player, round,
stage and timer state, and separate shared/individual lobby timing behavior.
These suggest reusable platform features, rather than adding a new web app for
individual experiments. [Participant hooks](https://github.com/empiricaly/empirica/blob/main/lib/%40empirica/core/src/player/classic/react/hooks.ts),
[lobby implementation](https://github.com/empiricaly/empirica/blob/main/lib/%40empirica/core/src/admin/classic/lobby.ts)

## What coopr already supplies

The existing humanize schema stores CSS at `survey.custom_css` and author hooks at
`questions.<name>.javascript.hooks["question.ready"]`. The runtime provides
`this.getQuestionContainer()`, question name/type and preview context, plus
`ep.log(eventName, payload)`. It supports a teardown returned by the hook.

Relevant source locations:

- `coopr/backend/app/models/humanize_schema_models.py`: supported hook names and
  source-size contracts, plus the survey CSS field.
- `coopr/frontend/src/components/Respond/routes/HumanSurveyId/surveyScript.tsx`:
  question lifecycle, DOM handle, context, logging and teardown.
- `coopr/frontend/src/components/Respond/routes/HumanSurveyId/surveyEventLog.ts`:
  buffered event delivery and session sequencing.
- `coopr/backend/app/helpers/human_surveys/custom_js.py` and
  `custom_js_review.py`: account eligibility, source identity and review.
- `coopr/frontend/src/components/Respond/routes/HumanSurveyId/Questions.tsx`:
  integration with the respondent question renderer.

The inspected `QuestionHandle` exposes only the container; `EpRuntime` exposes
only logging. There is no stable script-level `getAnswer`, `setAnswer`, or
workflow-state subscription interface in that surface yet. Scripts can manipulate
the DOM, but richer custom components would benefit from an explicit answer bridge
instead of relying on React input details. Those API names are proposals, not
existing methods.

The JavaScript executes with page DOM access; it is not an isolated iframe
sandbox. The existing eligibility, review, CSP and respondent-route controls must
remain in the hosting path. Account eligibility does not replace per-script review.

## Compatibility plumbing added in EDSL

A workflow step can now carry the existing humanize schema as serialized metadata:

```json
{
  "metadata": {
    "humanize_schema": {
      "survey": {
        "custom_css": ".edsl-question-text { color: #125b60; }"
      },
      "questions": {
        "amount": {
          "javascript": {
            "hooks": {
              "question.ready": "ep.log('question_shown', {kind: context.questionType});"
            }
          }
        }
      }
    }
  }
}
```

Workflow validation checks the schema against its survey. Humanize delivery
validates it again against the frozen rendered survey and forwards a detached
copy through the normal `Coop.create_human_survey` API. Hosted review/access
failures propagate; the adapter does not strip scripts and pretend delivery
succeeded. Tests use a recording provider, so this is not a claim of a deployed
coopr experiment or a hosted browser test.

The small local renderer rejects Humanize presentation settings explicitly. It
does not yet run those hooks or apply that stylesheet. The current Humanize
adapter creates a separate private survey and delivery per work item; that is a
compatibility boundary, not the desired persistent multi-participant session UI.

Within a template, wrap source strings in `{"$literal": "..."}` when they contain
JavaScript `${name}` expressions that must not be treated as template parameters.
Literal content stays data during expansion; the compiler does not execute it.

## Proposed participant component boundary

Keep three parts distinct in the portable experiment:

1. **Mechanism:** surveys and typed answers, workflow edges, state machines,
   group scopes, payoff expressions, deadlines and treatment assignments.
2. **Presentation:** existing humanize configuration, JS/CSS sources or pinned
   component assets, plus declared interface requirements.
3. **Evidence:** frozen observations, submitted answers, accepted state revisions,
   payoff records and separately identified browser telemetry.

A future versioned browser bridge should supply an authorized observation,
current answer, an answer update function, and lifecycle cleanup. A richer game
surface can subscribe to declared public/group/own observations and send typed
commands. The server resolves the participant from the session and validates each
command against the experiment. A component must not choose another participant,
update arbitrary state, determine its own authoritative payoff or change the
workflow graph.

Browser animation and timers are presentation. A price clock or deadline must use
server-owned persisted time and an explicit tie/late-action rule. `ep.log` events
are buffered behavioral evidence, not settlement commands or proof that an action
was accepted. Preserve the existing session sequence/completeness metadata when
joining telemetry to work items and responses.

The local runtime now implements a first version of this observation boundary:
`metadata.live_observation` selects declared read targets and a presentation
template. Browser polling refreshes its text without replacing form inputs.
Submissions attach an observation ID, which is journaled atomically with the
accepted answer and retained across retries/restart. Model participants receive
the same text. Private changes that leave displayed text unchanged do not change
its visible ID. `latest_state` execution permits an older recorded observation,
while commands still check current state. This is local infrastructure, not a
deployed coopr subscription or custom-JavaScript answer SDK. See the
[live workflow contract](en/latest/workflows.mdx#live-information-beside-a-stable-form).

A visual allocation board can emit the same allocation vector used by AI and
human respondents today. A reaction-time or real-effort task is different: an
LLM answering a textual score question has not performed the browser task. Such
a component should declare that browser execution is required; an AI participant
can use a browser executor if the protocol permits it. Do not silently invent
missing click or timing evidence for API-only model interviews.

## Concrete implementation sequence

1. **Host one persistent workflow session in coopr.** Use one participant URL,
   the existing question components, the pinned humanize schema, and server-owned
   workflow/state persistence. Preserve resume and duplicate-submission behavior.
2. **Add a stable answer bridge and one reusable custom allocation view.** Drive
   both the standard budget form and a visual sanction board into the same answer
   schema; compare resulting vectors and settlement in Playwright rehearsals.
3. **Add durable stage deadlines and lobby policies.** Specify timeout defaults,
   cancel/start behavior and replacement policy as data. Test expiry races,
   disconnect/reconnect and restart against the same recorded deadline.
4. **Add reactive scoped observations.** Exercise them with a clock auction or
   market. Record both what a participant observed and what the server accepted;
   test late actions and unauthorized observations.
5. **Add treatment batches and an experimenter console.** Reuse the template
   catalog and inspect the same durable event/state records used by tests.

This work complements the full experimental-paradigm coverage map; it does not
replace that goal. The template catalog provides mechanism fixtures for proving
that the hosted interface preserves the same rules and information boundaries.
