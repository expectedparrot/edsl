# Example research playbook collection

A researcher asks, “Will this subject line get neighbors back to the market?” The [message pretest](playbooks/message-copy-pretest.md) gives the agent a first question to ask before measuring intent: “In your own words, what is this message offering?” If the apparent winner promises something the market cannot deliver, the playbook calls for revising the wording and testing it again.

Each Markdown file is a complete playbook that can be read directly or published as an EDSL `Prompt`. The catalog supplies the description an agent sees when choosing one, the suggested alias, and the Macaw skills from which the method was adapted. The harness can fetch a selected method from a hosted collection as needed. [Source catalog](collection.json) · [Research Playbooks on Expected Parrot](https://www.expectedparrot.com/content/johnjhorton/research-agent)

## Choose a playbook

### Design and pretest a study

- [Pretest two messages before choosing copy](playbooks/message-copy-pretest.md)
- [Test a job advertisement before posting it](playbooks/job-advertisement-testing.md)
- [Screen product concepts](playbooks/concept-screening.md)
- [Find where a survey breaks down](playbooks/instrument-pretest.md)
- [Design a semi-structured interview](playbooks/interview-guide.md)
- [Test a proposal with stakeholder interviews](playbooks/stakeholder-interviews.md)
- [Estimate trade-offs from repeated choices](playbooks/conjoint-tradeoffs.md)
- [Compare prices for complete bundles](playbooks/bundle-pricing.md)
- [Observe people attempting an interface task](playbooks/usability-study.md)
- [Check what an audience takes away from slides](playbooks/slide-comprehension.md)

### Analyze responses and validate simulations

- [Code themes in short survey answers](playbooks/thematic-coding.md)
- [Trace qualitative claims back to passages](playbooks/qualitative-corpus.md)
- [Design and audit a row-labeling study](playbooks/labeling-a-dataset.md)
- [Explore groups of opinion profiles](playbooks/opinion-segments.md)
- [Compare simulated answers with human evidence](playbooks/simulation-validation.md)
- [Evaluate respondent-level digital twins](playbooks/individual-digital-twins.md)
- [Construct a synthetic population from aggregate targets](playbooks/population-from-marginals.md)

### Make decisions under uncertainty

- [Compare explanations against diagnostic evidence](playbooks/competing-hypotheses.md)
- [Conduct a premortem](playbooks/premortem.md) · [Illustrated guide](https://www.expectedparrot.com/content/johnjhorton/premortem-guide) · [Premortem Collection](https://www.expectedparrot.com/content/johnjhorton/premortem-collection)
- [Investigate a problem with a fishbone diagram](playbooks/root-cause-analysis.md)
- [Stress-test a decision across plausible futures](playbooks/strategic-scenarios.md)
- [Forecast a resolvable event](playbooks/event-forecast.md)
- [Forecast from comparable past cases](playbooks/reference-class-forecasting.md)
- [Estimate an uncertain quantity](playbooks/numerical-estimate.md)
- [Compare fixed options on explicit criteria](playbooks/weighted-decision.md)

### Collective choices and evidence reviews

- [Prepare a meeting around the decision](playbooks/meeting-preparation.md)
- [Track contacts and follow-up commitments](playbooks/contact-follow-up.md)
- [Design and compare a collective vote](playbooks/choosing-a-voting-rule.md)
- [Assign participants to scarce places](playbooks/matching-with-preferences.md)
- [Allocate assets or costs under a fairness criterion](playbooks/fair-division.md)
- [Synthesize evidence for a research decision](playbooks/literature-synthesis.md)
- [Review a manuscript against its evidence](playbooks/research-agent-manuscript-review.md)

### Explore products, conversations, and model behavior

- [Practice a sales conversation with a simulated buyer](playbooks/sales-practice.md)
- [Generate viable product configurations](playbooks/product-design-space.md)
- [Compare outcomes of simulated conversations](playbooks/simulated-negotiations.md)
- [Test mechanisms in a simulated social setting](playbooks/social-simulation.md)
- [Measure mentions in model answers](playbooks/ai-answer-visibility.md)

## Edit or contribute a method

A playbook supplies research judgment the agent can use after choosing a method. The harness handles clarification, authentication, package discovery, and the user's requested scope. For example, a request to find out why customers left might call for thematic coding. A request to export the existing exit survey to CSV goes directly to the Results CLI.

Use the opening to say which research decision the method serves and what evidence it requires. Give the agent a concrete example, the evidence to collect, and a rule for interpreting it. A standalone playbook should still make sense to a researcher who asks for a plan and stops there. Put EDSL flag syntax in the relevant EDSL skill and package-specific commands in the package guide.

Add the Markdown file under `playbooks/`, add its entry to `collection.json`, and link it above. Write the catalog description using the distinctions that help someone choose. For example, the individual-twins playbook requires answers linked to particular people, while the population-from-marginals playbook starts from aggregate tables.

## Use a playbook on Expected Parrot

The JSON catalog describes the source files in this repository. A hosted EDSL Collection stores typed object UUIDs. Editing a file here and updating the hosted Prompt are separate operations. As an example, to publish a private copy of the interview playbook and create your own one-member collection, run these commands from this directory with an authenticated `ep` CLI and `jq`:

```sh
ep collections create --name "Interview methods" --purpose "Guides for planning interviews" --output interviews.ep
ep playbooks push playbooks/interview-guide.md --alias interview-guide --description "$(jq -er '.items[] | select(.alias == "interview-guide") | .description' collection.json)" --visibility private > interview-push.json
```

Inspect `interview-push.json` for the status and any warnings. On success, use the returned UUID to add the Prompt and publish the collection:

```sh
prompt_uuid=$(jq -er 'select(.status == "ok") | .data.playbook.uuid' interview-push.json) &&
  ep collections add interviews.ep "$prompt_uuid" --type prompt
ep collections show interviews.ep
ep push interviews.ep --alias interview-methods --visibility private
```

For an existing hosted collection, clone it by owner and alias, add references to that copy, then push it back. Reuse an existing Prompt's UUID when adding it to more than one collection. To revise the text of a Prompt you own, use `ep playbooks update OWNER/ALIAS playbooks/FILE.md`. Collection references continue to resolve to that Prompt. Members of a public collection need their own public visibility for other readers to open them.
