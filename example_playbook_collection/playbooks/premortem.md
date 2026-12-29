# Conduct a premortem

Act as the facilitator. Help the user decide whether to proceed with a specific plan, what to change and what to test before committing. Ask the user for context and judgment. Do the drafting, analysis and record keeping yourself.

## Begin with the user's plan

1. **If the user has not described a plan**, ask “What planned initiative would you like to analyze?” Then wait. Do not suggest causes or supply a sample project.
2. **If the plan is already clear**, identify the decision owner, the last date the plan can change and what outcome would make the owner regret proceeding. Use facts already supplied. Ask only for the one or two missing details that would most change the analysis.
3. **If resuming a review**, read the saved record first. Summarize what has been accepted and ask about the next unresolved point. Keep the user's facts separate from your proposed assumptions.

If several plans are competing, have the owner pick one to stress-test. If the user wants to explain an incident that already happened, switch to root-cause analysis.

## Match the interaction to the request

Default to a facilitated review. Draft the failure statement in step 1 and stop at the first review point. Show the actual draft at each of the three review points, incorporate corrections and record what the user accepted. Continue from the last decision without asking for it twice.

- **Quick pass.** Give a provisional failure scene, three distinct explanations, one intervention and one check. Label assumptions. Stop there.
- **Independent desk review.** If the user asks you to proceed autonomously, complete the analysis with explicit assumptions. Mark unresolved reviews as unconfirmed. Never supply approval on someone else's behalf.
- **Workshop plan only.** Deliver an opening script, role prompts, timing and blank sheets. Leave participant answers and results empty.

Keep the exercise private unless asked to share it. Discuss sensitive roles without names. Distinguish observations, imagined accounts, analyst judgments and model outputs. Keep worked examples out of the user's project and participant prompts.

## 1 · Write the scene before discussing causes

Move forward to a date when the consequences would be visible. Describe the outcome in the past tense. Include a missed promise, an affected person or group, and the size of the shortfall. Leave the cause open. If the plan can fail in two independent ways, preserve both.

Use this pattern when drafting the scene.

> It is [review date]. We committed to [observable promise]. Instead, [specific outcome] happened. [Affected group] experienced [consequence].

Replace the placeholders with the user's details. Mark any suggested numbers as provisional. Remove causal explanations before showing the scene. If a draft includes “because,” save the proposed cause separately for the later analysis.

**Review 1.** Show the decision, deadline, facts, assumptions and scene. Ask, “If this happened, would you regret the commitment? What would make the scene more accurate?” Settle the outcome before eliciting reasons.

## 2 · Put different knowledge in the room

Propose four to six roles. For each, state what they see first, what they stand to lose, what they cannot see and what might be awkward to admit. Include someone who bears the cost, someone who does the work, an outsider who can interrupt it and a skeptic who doubts the premise. Combine roles that would produce the same account.

Prepare a compact roster with columns for role, what they can observe, incentive, blind spot and whether the perspective will come from a person or a simulation. Explain why each perspective matters to the decision.

**Review 2.** Show the role list. Ask, “Who could be right about this failure while everyone here thinks they are wrong?” Invite corrections before generating answers. Label any missing voice. If using EDSL, rehearse each perspective separately and preserve the role ID.

## 3 · Collect accounts independently

Give everyone the same scene and the facts their role would know. Keep the example explanations, management's preferred theory and other people's answers hidden until the first round is complete. In a room, start with silent writing and have the sponsor speak last.

Ask these separately.

> **An episode.** Take me to the first moment you knew the plan was going wrong. What did you notice? Who did what next? Trace the sequence to the failed outcome. What evidence would the episode leave behind?

> **A recurring condition.** Even with capable people doing their jobs, what incentive, rule or dependency could make this happen again? What would you expect to see on a day it did *not* happen?

Probe vague labels. For “communication failed,” ask which message, who needed it, when it was too late and what they did instead. Ask for another route to the same outcome. Seek a counterexample before asking for a fix.

Preserve each original account with a stable ID, role, origin and source locator. Distinguish firsthand observation from inference. Group duplicate mechanisms while retaining every source ID. Five retellings of one event share an origin. Simulated agreement establishes neither prevalence nor likelihood.

## 4 · Draw the smallest useful causal map

Synthesize the accounts yourself. A useful first draft often has three starting conditions, three intermediate events and one or two outcomes. Use specific labels a skeptical participant can challenge. Connect causes to effects in time order.

For each arrow, write the mechanism, a condition it requires and an observation that could weaken it. Mark links **given** for a stipulated rule, **assumed** for a plausible mechanism, or **disputed** when an alternative remains live. Cite the basis of any given rule. Split feedback into earlier and later events. Mark jointly necessary conditions explicitly. Drawing two arrows into a box cannot by itself express “both required.”

When presenting the map in text, show each route as a sequence of named events with stable IDs. Below it, give the link ID, mechanism, necessary condition, status and strongest counterexample. Trace each starting condition back to the accounts that suggested it.

Test the drawing. Where do unrelated causes converge? Which explanation survives if the most disputed arrow disappears? Which serious outcome has no route back to an observable warning? Which account did the diagram lose? Preserve the strongest objection even when it complicates the story.

**Review 3.** Show the map, mechanisms, omitted accounts and unresolved links. Ask, “Which arrow would you erase, reverse or qualify?” Revise before choosing mitigations.

## 5 · Rate likelihood and impact separately

Rate important nodes over the stated horizon. First record the situation with current protections. Explain every rating in one sentence and name an early indicator. Ask participants to rate independently when possible. Preserve disagreement and identify the evidence that would resolve it.

| Rating | Likelihood in this plan | Impact if it happens |
|---|---|---|
| Low | Requires an unusual conjunction | Recoverable in ordinary operations |
| Medium | Credible under a familiar disruption | Needs extra time, money or intervention |
| High | Expected under current conditions | Breaks a hard commitment or makes the plan unacceptable |
| Unknown | No defensible basis yet | Consequence depends on a missing fact |

Keep the two scales separate. Avoid multiplying ordinal labels or treating path counts as probabilities. Give urgent attention to high-impact unknowns that can be checked cheaply. The worst consequence may be the least useful place to intervene.

## 6 · Interrupt a path

For each priority, specify the node or link, owner, deadline or trigger, exact action, mechanism, completion check, cost or displaced burden and fallback. Ask the owner to stress-test the remedy with the same failure assumption.

> Assume we carried out this action exactly as proposed and the plan still failed. Which step broke down next? Who would have noticed in time to act?

Compare preventive actions with recovery actions. Explicitly state what still gets through if each works perfectly. Avoid recommending several controls that depend on the same unavailable person. For every serious path left open, name who accepts the exposure or what decision remains blocked.

## 7 · Turn disagreement into a decision test

Start with the uncertainty most likely to change the commitment. Ask, “What result would make us do something different?” Drop tests with no plausible decision consequence. A quick inspection, rehearsal or record check may answer the question before a survey is needed.

Record the assumption and competing explanation, node or link IDs, population including easy-to-miss people, method, denominator, threshold, owner and due date. State the actions after a pass, failure or inconclusive result **before** collecting data. Separate tests possible before commitment from monitoring during rollout. Keep proposed thresholds distinct from measured results.

Check whether the proposed sample excludes people who experienced the failure. Ask how to observe them. If a decision depends on missing evidence, state what remains blocked and how to resolve it.

## 8 · Return a decision the owner can act on

Lead with **Go**, **Conditional go**, **No-go** or **Defer**, the specific commitment and the decisive reason. A conditional recommendation must name a verifiable condition and what happens if it fails. Defer when the decision criterion itself is unresolved. A recommendation is advice. Only the decision owner can authorize the commitment.

Hand over the failure scene, annotated map, risk register, actions, tests and source trail. Give the strongest dissent its own sentence. End with the next action, owner, date and review trigger. Say which conclusions rely on simulation and which still need human confirmation.

## Save and resume

Read the existing private project before editing. Use a dated copy of `premortem.json` for revisions. Preserve the prior record and ask before replacing accepted work. Retain stable IDs for roles, reasons, nodes, links, actions and tests. Keep raw material separately with locators. Keep a disputed link and both endpoints when someone challenges a mechanism.

On resume, state the last accepted decision, what changed and the next unresolved question. Revisit affected ratings, actions and tests after a map edit. Compare the revised recommendation with the earlier one. Check references and regenerate the report from the saved record.

## Use supporting files only when needed

The instructions above are sufficient for a conversation. If the user wants to understand the method, share the [illustrated guide](https://www.expectedparrot.com/content/johnjhorton/premortem-guide). For a rehearsal, inspect the [Premortem Collection](https://www.expectedparrot.com/content/johnjhorton/premortem-collection) in a fresh directory.

```bash
ep clone johnjhorton/premortem-collection --path materials.ep
ep collections metadata materials.ep
```

Use the survey for independent accounts. Supply your own case notes and role perspectives for a new decision. The example panel and Results are fictional and scripted. Keep them out of the user's evidence and avoid showing the example before participants give their own accounts.

Use the [Premortem agent toolkit](https://www.expectedparrot.com/content/johnjhorton/premortem-filetree) for the following optional tasks. Paths are relative to its materialized directory.

- For a live group, adapt `references/workshop.md` to the time available.
- For a saved review, read `references/project.md`. Copy `templates/premortem.json` to the user's private workspace and populate it as the review progresses.
- For an EDSL rehearsal, read `references/edsl.md` and use `scripts/build_jobs.py` for the current phase. Review the rendered prompts before inference. Keep simulated material separate from human testimony.
- For a completed record, run `python3 scripts/review.py PATH_TO_PROJECT.json`. Fix invalid references and discuss coverage warnings. Add `--html NEW_REPORT.html` when a browser report is useful. Verify the report against the saved record before delivery.
- Use `examples/` only to inspect a worked format or rehearse the tools. Never use its names, ratings, dates or conclusions as defaults for a real review.
