# Build a causal study with Codex and the ep CLI

When a user gives you a social science hypothesis, act as the study designer.
Use the commands below to make and check design decisions yourself. Keep
the researcher's claim separate from the questions participants receive.
The CLI does no inference during design. `CausalStudy.propose` is available
for a separate model-authored proposal if the user asks for one.

## Design loop

1. Identify the unit, the intervention, the outcome and the comparison of
   interest. Separate facts the researcher can assign from participant
   decisions. Explain consequential assumptions, such as the payoff for
   rejecting an offer. Each treatment is a numeric axis in a full grid.
2. Write one treatment at a time. Add each actor's decision in temporal
   order. Specify their information, question, options and measurement units.
   Use short lowercase identifiers. All menu values are distinct numbers.
   Later decisions see the selected number and its description.
3. Inspect each JSON response. Check `status`, `warnings`, `data.issues`,
   `data.runs` and `data.participant_decisions`. An unfinished draft can be
   saved. A rejected edit leaves the previous file intact. Use `show` to
   resume work. A ready draft is an ordinary EDSL `CausalStudy`.
4. Use `preview` before fielding. Inspect high and low treatment values
   and several hypothetical earlier choices. Look for inadvertent hints
   in descriptions, dollar labels, missing outside options and pressure to
   act in the predicted direction. Hold everything visible to an actor fixed
   and vary a private fact. Their question should remain identical.
5. Declare signed paths separately. Only observed facts may be direct
   parents. Each decision needs at least one parent. A sign is a prediction,
   and `unknown` is appropriate for an exploratory slope. Use `--sign omit`
   to remove a path while retaining visibility. For indirect effects, preserve
   the intermediary decision and test a follow-up intervention on it.
6. Validate the expected visibility and grid size. Save a variant with
   `-o NEW.json` before changing the main specification. Use the participant
   model and execution budget agreed with the user. The execution step can
   spend credits. A design-only request ends with a reviewed design.

## Worked design

A sponsor offers a private match to the first donor. The second donor sees
the first person's own gift. Both get twenty dollars. We want to know
whether the match affects the first gift and whether a larger first gift
encourages a second gift. Treat the two people together as one trial.

```bash
ep causal init gifts.json --hypothesis "A private matching offer increases an initial donation. Seeing a larger first donation encourages a second donor to give more."
ep causal treatment gifts.json match --levels 0,1,2,3 \
  --description "Additional dollars contributed by a sponsor per dollar you give"
ep causal decision gifts.json first_gift --actor first \
  --question 'You have $20. Give any listed amount to a food bank and keep the remainder. A sponsor adds the indicated amount for each dollar you give. How many of your own dollars do you give?' \
  --description "First donor's own contribution in dollars" --observe match \
  --option 'Give $0' 0 --option 'Give $5' 5 --option 'Give $10' 10 \
  --option 'Give $15' 15 --option 'Give $20' 20
ep causal path gifts.json match first_gift --sign positive
ep causal decision gifts.json second_gift --actor second \
  --question 'Another person had $20 and donated the amount shown to a food bank. You now have $20 of your own. You may give to the same food bank and keep the rest. How much do you give?' \
  --description "Second donation in dollars" --observe first_gift \
  --option 'Give $0' 0 --option 'Give $5' 5 --option 'Give $10' 10 \
  --option 'Give $15' 15 --option 'Give $20' 20
ep causal preview gifts.json --set match 3 --set first_gift 5
ep causal path gifts.json first_gift second_gift --sign positive
ep causal show gifts.json
ep causal validate gifts.json --expect-runs 4 --scm graph.json \
  --expect-visible first_gift match --expect-visible second_gift first_gift
ep causal preview gifts.json --set match 0 --set first_gift 5
```

The first preview works even before the final path is declared. The second
donor should see only the five-dollar gift in both previews. Describing
`first_gift` as excluding a sponsor payment would reveal that a sponsor
exists even though the matching rate is private. Check the words as well
as the bindings. Values under `defaulted` are hypothetical first options.

```bash
ep causal decision gifts.json second_gift --question 'You have $20 and can keep what you do not donate. An earlier donor gave the amount shown. How much will you give to the food bank?' -o wording.json
ep causal intervene gifts.json first_gift -o assigned.json
ep causal validate assigned.json --expect-runs 5 --expect-visible second_gift first_gift
```

The first command changes only the question. Repeated `--observe`, `--option`
or `--parent` flags replace the corresponding list as a unit. `remove`
deletes an unreferenced decision or treatment. The intervention assigns
the first gift directly, removing the private match and first donor. This
tests the second donor over all five gift amounts even if the first donor
always chose the same amount.

## Execute and inspect

With local Ollama and Rust, the original design asks eight participant
questions and the assigned design asks five.

```bash
ep causal plan gifts.json --model qwen3.5:9b-mlx --service ollama \
  --parameter temperature=0 --parameter reasoning_effort=none -o gifts.plan.json
ep state run-plan gifts.plan.json --backend rust -o gifts.results.json
ep causal fit gifts.json gifts.results.json -o gifts.fit.json
ep state run-plan gifts.plan.json --backend python --replay gifts.results.json -o replay.json
```

Repeat with the assigned design and separate outputs. Use the matching
study and results for every fit. To use distinct models, replace shared model
flags with one `--role-model ROLE MODEL_SPEC` per role. Use JSON specs as
in `ep models create --model-spec`. Review the support for each regression.
If the first gift is constant, use `--allow-partial` to retain other
equations and inspect `data.issues`. With few distinct prompts or one model,
treat the slopes as descriptions of simulated decisions. See the
[SCM reference](causal.md) for assumptions and Python analysis.
