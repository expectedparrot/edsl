# Declarative experimental economics templates

Goal: portable, configurable templates for the major experimental-economics
paradigms, improved by actually rehearsing their mechanisms. Experiment authors
must be able to add a template as data without implementing a Python callback,
new game-specific runtime class, or server route.

## Definition of done

- Templates are distributed as data, with parameter contracts, mechanism and
  information-policy descriptions, source references, and explicit limitations.
- Generic CLI commands list, inspect, instantiate, and rehearse them. Instantiation
  emits a native WorkflowExperiment, executable by the standard runtime.
- Deterministic accounting belongs to workflow expressions or shared-state
  machines, never an LLM's prose. Model and human assignments are data.
- Every supported template has replay cases checking outcomes and exposures,
  including relevant rejection, boundary, tie, and zero-transfer cases.
- Browser rehearsals cover supported decision widgets, barriers, conditional
  branches, private information, and restart; AI rehearsals inspect actual prompts.
- Repeated designs preserve declared participant history and group isolation.
- Findings are recorded with a reproduction, fix, and regression evidence.
- A template is not marked supported merely because it compiles or launches.
  Approximate mechanisms are labeled, and do not close a canonical mechanism's gap.

## Coverage map

Every family below now has native data templates and deterministic rehearsal
coverage. The final audit maps each family to its implemented treatments; this
is coverage of the stated scope, not every experimental-economics protocol or
an assertion that all numerical treatments reproduce a published study.
Different treatments share a template when the rules are explicitly parameterized.

| Family | Required paradigms / treatments |
| --- | --- |
| Social preferences | Dictator, ultimatum, trust, gift exchange, third-party punishment |
| Social dilemmas | Linear public goods, threshold with refund, targeted punishment, common-pool resource, volunteer's dilemma |
| Matrix games | Prisoner's dilemma, stag hunt, chicken, battle of the sexes, matching pennies |
| Coordination | Minimum effort, median effort, beauty contest, market entry, traveler's dilemma |
| Bargaining | Nash demand, finite alternating offers with discount and disagreement payoffs |
| Auctions | First price, second price, all-pay, common value, ascending/English, descending/Dutch, multi-unit uniform/discriminatory, procurement |
| Markets | Cournot, Bertrand, posted offer, call market, continuous double auction, finite-horizon asset market |
| Information | Sender-receiver signaling/cheap talk, information cascade, Bayesian updating, proper-score belief elicitation, peer prediction |
| Individual choice | Risk multiple-price list, time multiple-price list, Allais, Ellsberg, BDM valuation, sequential search |
| Competition and labor | Tullock contest, real-effort piece rate/tournament and selection |
| Matching | Deferred acceptance and serial dictatorship with capacities |

The breadth map draws on the repository's existing handbook game catalog and
[Kagel and Roth's handbook contents](https://www.web.stanford.edu/~alroth/handbook.html).
For canonical social-preference protocols see the
[Social Preferences experimental-instructions appendix](https://www.cambridge.org/core/books/abs/social-preferences/experimental-instructions/E4447C6E8952C43D8507B0B5B1DCEE85).
Individual preference elicitation is also covered by
[J-PAL's measurement resources](https://www.povertyactionlab.org/resource/repository-measurement-and-survey-design-resources).
These are protocol families, not assertions that any specific treatment replicates
a published study. Templates document their actual implemented rules.

## Implementation sequence

1. Generic data template loader, parameter expansion, CLI and replay evidence.
2. Sequential allocation games and sealed simultaneous games; repair issues found
   in dynamic response bounds, exposure, branch settlement, and private feedback.
3. Auctions, information, elicitation, and targeted multi-player mechanisms.
4. Market institutions, clock protocols, effort and matching; add generic runtime
   capabilities when necessary rather than silently simplifying the mechanism.
5. Full coverage audit against the table, boundary cases, browser rehearsals,
   documentation, and packaging verification.

## Findings from experimentation

- Existing gallery trust-game examples enforce a dynamic return bound at submit
  time, but render the static maximum of 30 in the browser. This mismatch must be
  repaired generically before treating trust as a supported live template.
- Existing gallery single-item auction examples return all tied winners, without
  allocating one object. They are source examples, not complete auction templates.
- Existing gallery public-goods punishment uses total punishment expenditure
  without a recipient-specific sanction matrix. It does not satisfy targeted
  punishment coverage.

## Current status

The catalog contains 58 data-only templates with 480 deterministic rehearsal
cases. Source files are in `edsl/workflows/template_data/`. The implementation is
in `edsl/workflows/templates.py`, with no game-name dispatch or game-specific
Python callbacks. The generic CLI lists, shows, builds and rehearses the files.
The coverage map is implemented; the final audit and evidence are below.

The original implementation batches included:

- Dictator, ultimatum, impunity, trust, and Nash demand.
- Prisoner's dilemma, stag hunt, chicken, battle of the sexes, matching pennies.
- Linear public goods, provision-point public goods with and without refund,
  volunteer's dilemma, minimum/median effort, market entry, and beauty contest.
- Cournot, Bertrand, posted-offer, call markets and action-limited continuous
  double auctions; first-price, second-price, all-pay
  and procurement auctions.
- Public goods with targeted punishment and renewable common-pool resources,
  both using scoped persistent native shared-state machines.
- Gift exchange, third-party punishment, traveler's dilemma, and finite alternating
  offers with separate discount factors and deadline disagreement payoffs.
- Risk and time multiple-price lists with complete choice tables, optional
  monotonicity, and reproducible selection of one payoff-relevant row per round.
- Sender-receiver cheap talk with labels or free text; binary-event quadratic
  belief elicitation with optional signals for Bayesian updating.
- Sequential information cascades and common-prior peer prediction, with
  explicitly limited private views and independent group-round state.

First batch evidence (7 December 2026; historical counts):

- `tests/workflows/test_experiment_templates.py`: 119 passing tests, including
  all 82 payoff/exposure/bounds cases, custom data-file loading, parameter
  rejection, save/load, AI routing, private history, restart and an actual EDSL
  test-model prompt check. The latter is a software test, not a behavioral study.
- `tests/workflows/test_template_browser.py`: browser scenarios cover distinct
  participants, zero/contingent bounds, refund failure, rejection, group isolation,
  sealed choices, auction priority ties, reserve pricing and private values.
- Regression checks also passed for workflow contracts, portable experiments,
  authoring, query contracts, live delivery and participant history. This is a
  focused verification scope, not a claim that the entire repository suite ran.
- A built wheel contained all 22 JSON template sources. The package manifest and
  `.gitignore` explicitly include these sources.

Issue fixes made during these rehearsals:

1. **Displayed contingent bounds:** coordinator opening now evaluates and freezes
   dynamic numerical bounds in the questionnaire. The trust return-limit case
   formerly displayed 30 despite accepting at most 6; it now displays 6. A zero
   transfer correctly displays and accepts only zero. Both rejection and resume
   are tested.
2. **Auction identity accounting:** generic submission maps now expose their
   participant identity, allowing allocation/payment/payoff expressions to name
   one winner. No auction callback is involved. Tied-bid rehearsals reverse the
   arrival order and verify the declared priority rule.
3. **Prize sharing:** generic collection membership and length support beauty-
   contest prize division across all tied winners, with exact payoff assertions.
4. **Packaging:** the repository's blanket JSON ignore rule initially hid the
   template sources. A targeted exception and wheel-content check now prevent
   distributing the engine without its catalog.

Second batch evidence (7 December 2026):

- 241 tests passed across templates, stateful accounting/recovery, live delivery,
  workflow contracts and authoring. Two subsequently added template cases also
  passed: initially empty stock and two-player zero-budget punishment.
- All 19 Playwright scenarios passed, including targeted sanctions, resource
  depletion and two independent resource groups. Participants used separate
  browser contexts, and invalid punishment vectors returned rejection responses.
- Concurrent submissions conserve stock and remain isolated by group. Duplicate
  requests preserve state; changed retries fail. A simulated lost acknowledgement
  after settlement recovers without applying extraction or earnings twice.
- An actual EDSL test-model budget interview produces the expected recipient
  allocation and payoffs. This checks model-result integration, not behavior.
- After factoring repeated machine definitions into template bindings, 29 focused
  stateful/template integration checks passed again. A fresh wheel contains all
  24 template sources and their 94 rehearsal cases.

New integration fixes: the live browser supports native budget questions; budget
maps, raw model lists and EDSL translated lists normalize to one canonical map;
allocation contracts reject nonfinite values and booleans; the template expander
preserves native `$answer` and `$current` references. Rehearsals now verify saved
machine fields as well as derived workflow outcomes.

Third batch evidence (7 December 2026):

- Gift exchange has six cases checking wages, induced effort costs, worker losses,
  and parameter changes. Third-party punishment has six cases covering no sanction,
  binding floors, an unfloored loss, full giving, and a zero observer budget.
- Traveler's dilemma has four cases covering equal/unequal integer claims and
  both claimant positions; a fractional claim is rejected.
- Alternating offers has eight cases: acceptance on turns one, two and three;
  disagreement at the deadline; asymmetric and zero discounts; a one-turn
  deadline; and eight turns. Checks verify skipped branches have no answers or
  rendered surveys, and inspect the persisted settlement for every negotiation.
- 219 tests passed across the complete template catalog, history, bargaining
  integration and workflow contracts. Tests cover a real EDSL test-model
  counteroffer, group-private wage observations and interrupted acceptance.
- All 25 Playwright scenarios passed, including early agreement, asymmetric
  discounting and deadline disagreement. A fresh wheel contains all 28 templates
  and 118 rehearsal cases.

The bargaining work exposed recursive duplication in participant recall: selecting
turn two also copied the history prepended to that turn. The reproduction failed
at turn three. The coordinator now atomically stores each question's original
rendered stem separately, while retaining the complete displayed survey. An
eight-turn regression verifies explicit selections occur once and prompt growth
is linear. Legacy-run tests preserve already-recorded displays and safely fall
back to old text when separate stems are unavailable.

The user's Empirica/coopr direction is recorded in
`docs/empirica-coopr-experiment-design.md`. Coopr's existing question-ready hooks,
CSS, teardown and event logging were inspected. EDSL now validates and forwards
step-level `metadata.humanize_schema` through its Humanize delivery adapter; the
local renderer explicitly rejects unsupported hosted presentation settings. A
literal template directive preserves JavaScript interpolation without evaluating
it. This is compatibility plumbing; persistent hosted sessions, stable component
answer APIs, durable deadlines/lobbies and reactive observations remain work.
The adapter/presentation, legacy delivery, workflow authoring and local-live
regression run passed 67 tests. Hosted coopr end-to-end execution was not run.

Fourth batch evidence (7 December 2026):

- Risk MPL has eight cases: all A, all B, one switch, multiple switches,
  changed payoff scales across groups/rounds, the certain final row, an exact
  lottery-draw boundary, and a low outcome. Time MPL has six cases covering
  sooner/later choices, switching, front-end delay, repeated independent groups,
  and a custom table with a zero amount.
- Matrix questions now render as accessible radio tables in the live browser.
  The model and browser paths accept the same literal row-to-option mapping.
  Optional monotonicity is a serialized response contract, disabled by default.
- Initial regressions reproduced silent dropping of extra rows, acceptance of
  boolean `true` as numeric choice `1`, and truthy coercion of a serialized
  `"false"` monotonicity flag. These now fail explicitly. StrategyTable also
  inherits its parent's constructor validation instead of bypassing it through
  a generated dataclass initializer.
- Native seeded expressions release payment selection only after submission.
  Tests verify separate groups, no premature prompt exposure, immutable retries,
  restart, and actual EDSL test-model interviews for both price lists. Seeds and
  draw keys are pinned; demo seeds are public and require replacement for
  fieldwork. Time outcomes record a delay, not a scheduled money transfer.
- The complete catalog and initial matrix regressions passed 185 tests. The
  expanded matrix/model/restart checks plus authoring, live and stateful
  regressions passed 94 tests. Four new Playwright scenarios passed; the risk
  table screenshot was visually inspected. The wheel contains all 30 templates
  and 132 rehearsal cases. The repository-wide suite was not run.

Fifth batch evidence (7 December 2026):

- Sender-receiver cheap talk has nine cases: aligned preferences, sender-optimal
  action, an ignored message, negative payoffs, both state boundaries, ordinary
  free text, template-looking text, and independent groups/rounds. Native state
  views hide the state from the receiver until action and settlement.
- Belief elicitation has eleven cases covering known priors without signals,
  correct and incorrect certainty in both events, informative/uninformative and
  perfect signals, asymmetric priors, fractional reports, and a zero prize.
  Quadratic token scoring and the post-report Bayes benchmark are native data
  expressions. This does not claim binarized-scoring coverage.
- The literal-message rehearsal initially failed: nested rendering interpreted
  participant-provided Jinja text. Workflow templates now expand once, and frozen
  stems remain verbatim in model prompts. Arithmetic, control-flow and unknown
  reference strings are covered. Browser text nodes also preserve HTML as text.
- A broad run passed 240 checks, including the entire 199-test template catalog,
  and caught one batched-AI prompt regression introduced by the new quoting.
  Batch presentation now resolves the participant-specific frozen-text lookup
  before protecting its contents. The corrected portable-experiment,
  information-game and choice-table suites passed 42 checks, including actual
  test-model prompts and private batch text. Another 77 history, authoring and
  live checks passed. The repository-wide suite was not run.
- Four new Playwright scenarios passed. Integration checks cover private views,
  cross-group item rejection, asymmetric Bayes benchmarks, hidden model-prompt
  information, and lost-acknowledgement recovery for both stateful settlements.
  The final wheel includes 32 templates, 152 cases, and the batch-rendering fix.

Sixth batch evidence (7 December 2026):

- Information cascade has eleven cases covering correct/incorrect predictions,
  private-signal following, alternating choices, uninformative/perfect signals,
  independent groups/rounds, twelve positions, a zero prize, and scripted correct
  and incorrect cascades with later contrary signals. All earlier predictions
  are displayed in numeric decision order; other private signals are withheld.
- Peer prediction has nine cases covering signal reports, opposite reports,
  uniform and mixed reports, reversed arrival order, asymmetric priors,
  independent rounds, perfect signals and a zero prize. Payments use a quadratic
  score against a fixed cyclic peer, with conditional probabilities computed
  from the common prior. Truthfulness is not uniquely implemented.
- The cascade restart reproduction failed because canonical JSON sorting moved
  dependent initial fields before their sources. The shared-state interpreter
  now initializes by dependency order and diagnoses cycles. This also resolves
  a contradiction in the manual between field-order independence and the old
  initialization wording. Tests cover sorted serialization, forward and dotted
  references, cycles, and recovery after a committed choice loses its reply.
- The 22 new catalog/roundtrip checks passed, as did nine information integration
  checks and 54 focused initialization/resource/type checks. Four new browser
  scenarios passed. Model tests inspect the final participant's actual prompt;
  concurrent peer submissions preserve sealed displays and settle exactly once.
- The built wheel contains all 34 templates and 172 cases, including the
  initialization fix. Broader verification passed 734 shared-state tests
  (11 skipped; the Postgres backend file was excluded) and 252 catalog,
  stateful, information and bargaining tests. This is not the repository-wide
  suite. The private-message test still emits an existing downstream validator
  render warning; assertions verify the actual model prompt preserves the text.

Seventh batch evidence (7 December 2026):

- Bertrand has eight cases: undercutting, two-way/all-firm ties, below-cost
  pricing, zero demand, zero/fractional prices, and repeated two-firm groups.
  Lowest-price firms split divisible demand equally. This treatment has common
  costs and unlimited capacity, with no differentiated goods.
- Posted offer has nine cases: sell-out, all-pass, tied prices, buyer/seller
  losses, unaffordable prices, zero inventory, zero-price sales with zero cash,
  and independent groups/rounds. Two sellers post simultaneously and four
  buyers shop sequentially. Dynamic choices and native settlement both enforce
  inventory and spending limits. No experiment-specific Python was needed.
- All 19 new catalog/roundtrip checks passed. Market integration tests verify
  sealed prices, restricted views, stock/cash conservation, recovery after a
  committed purchase loses its reply, unchanged-answer retry idempotency, and
  an actual test-model buyer's prompt and purchase. The market, live runtime,
  and Humanize presentation regression suites passed 27 checks.
- Four Playwright scenarios passed, including fractional Bertrand prices,
  posted-offer sell-out, budgets excluding every seller, and independent rounds.
  The built wheel contains all 36 templates and 189 cases. No new interpreter
  change was needed for these two mechanisms. The repository-wide suite was
  not run, and these are software rehearsals rather than behavioral evidence.

Eighth batch evidence (7 December 2026):

- Call market adds twelve cases covering competitive orders, all-pass,
  noncrossing/one-sided books, tied rationing and reversed arrival, zero prices,
  rejected-order price bounds, a fractional midpoint, buyer/seller losses, and
  independent groups/rounds. Three buyers and three sellers each have two
  separately valued units. Clearing, matching and settlement use native
  collection expressions; no additional runtime algorithm was registered.
- The first trading cases exposed shared mutable expected-result dictionaries
  in the development serializer: transfer updates contaminated payoff totals.
  Separating these fixture dictionaries fixed the expected values. The native
  settlement required no correction. All thirteen new catalog/roundtrip tests
  then passed, including the twelve execution cases.
- Four integration tests passed. Thirty seeded order books were each executed
  in both arrival orders and checked against independently enumerated feasible
  clearing-price volumes, conservation, limit-price feasibility and induced
  surplus. Tests also cover simultaneous submissions to independent groups,
  frozen private views, lost-acknowledgement recovery after final settlement,
  and the actual prompt/answer of a test-model seller.
- Three new Playwright scenarios passed: reversed tie arrival, rejected-order
  price bounds, and independent groups/rounds. The order-table screenshot was
  visually inspected. The built wheel contains 37 templates and 201 cases.
  The repository-wide suite was not run.

Ninth batch evidence (7 December 2026):

- Added versioned `live_observation` metadata: declared read targets, a title,
  a single-pass text template, and `latest_state` submission semantics. The
  browser updates the panel without replacing form inputs. Acceptance atomically
  links its saved observation to the submission intent; recovery/retries retain
  that link. Own history and `check-item` expose the accepted observation.
- Identical displayed text reuses its ID despite hidden state changes. Tests
  cover missing/foreign IDs, private views, literal Jinja/HTML, stale displays,
  immutable retries, recovery and actual model prompts. Unsupported batch,
  simulator and Humanize paths reject the capability before external calls.
- Fifteen observation checks passed within a 110-test coordinator/authoring/
  simulation/outbox run. A separate 56-test live/history/Humanize/portable run
  passed. The broader pre-CDA catalog and market run passed 260 checks. A legacy
  survey-equality test was updated to expect the earlier intentional verbatim
  presentation override while still comparing the entire remaining survey.
- Playwright verified input/focus preservation, literal text, foreign observation
  rejection, server restart and accepted evidence. A delayed-poll test exposed
  the need to invalidate pre-submission polls; the browser now ignores their
  responses rather than restoring a completed form. The panel screenshot was
  inspected. The wheel contains the new runtime and all 37 prior templates.

Tenth batch evidence (7 December 2026):

- Continuous double auction adds seventeen cases for resting-price execution,
  price/time priority, cancellation and reposting, duplicate-order rejection,
  inventory/cash constraints, zero/fractional prices, losses, action-limit expiry,
  voluntary exit, and independent groups/rounds. Settlement is a native shared-state
  transition; participants have independent action chains and live observations.
- A cancellation rehearsal exposed a generic replay-order bug: completing the
  whole ready batch delayed newly ready actions behind other participants. The
  replayer now reevaluates readiness after each response. A regression verifies
  accepted-event order. All eighteen new case/roundtrip checks and the 254 earlier
  catalog checks passed. Five pre-intent invalid-answer cases passed on rerun.
- Four integration tests verify independently advancing traders, concurrent
  buyers competing for one unit, cash/stock conservation, lost-acknowledgement
  recovery, idempotency, restricted views, and an actual test-model trader's prompt.
  Three Playwright scenarios passed; a strengthened cancellation rerun also proves
  a typed bid survives other traders' live updates. The screenshot was inspected.
  The wheel contains the runtime and all 38 templates/218 cases at this checkpoint.
  The repository-wide test suite was not run.

Eleventh batch evidence (7 December 2026):

- Added Allais common-consequence choices (13 cases), Ellsberg three-color
  ambiguity choices (11), and BDM buying (12). Paired choices submit together;
  payment selection is independent of the outcome draw. BDM covers equality,
  fractional bids, zero cash/price, induced-value losses, cash constraints and
  goods allocations. All outcomes use existing workflow expressions.
- Initial validation rejected an unsupported negation operator in the Ellsberg
  data; expressing it with existing equality fixed the template. Composition and
  numbered tickets stay hidden even after settlement, so repeated rounds do not
  accidentally disclose the mixture. Instructions state replacement and possible
  learning from prior colors, and describe random-question payment explicitly.
- Actual model testing found Agent trait sanitization altered literal item text.
  Item descriptions now use a public literal workflow value, preserving braces
  and HTML as data without changing Agent behavior. The 51 focused catalog,
  roundtrip, privacy, restart, invalid-parameter and model-prompt checks passed.
- Four Playwright scenarios passed, including paired choices, repeated independent
  urns, zero cash, and literal descriptions. Allais and literal-item screenshots
  were inspected. The wheel contains 41 templates and 254 cases. These are software
  rehearsals; no behavioral or preference estimates are claimed. The repository-wide
  suite was not run.

Twelfth batch evidence (7 December 2026):

- Sequential search adds eleven cases for early/final stopping, recall versus
  no recall, repeated independent searches, constant/zero offers, free search,
  fractional costs, losses and a single-draw horizon. Initial rehearsal caught
  transition expressions incorrectly assuming earlier assignments were already
  visible. Each assignment now computes from pre-command state, as the native
  interpreter specifies. Advancing charges once and reveals exactly one offer.
- Tullock contest adds sixteen cases for unequal/zero effort, every all-zero
  winner, ticket boundaries, reverse arrival, full expenditure, zero budgets/
  prizes and repeated independent groups. The whole-ticket design exposed the
  need for a generic `whole_numbers` allocation contract: Budget converts integer
  answers to floats. The opt-in contract rejects fractions before intent and
  canonicalizes exactly integral values for state commands. Existing divisible
  allocations retain their behavior; browser constraints match the declaration.
- All 29 catalog/roundtrip checks and five integration checks passed. Recovery
  tests lose acknowledgements after a committed draw and prove no repeated charge
  or reroll. Concurrent contest submissions conserve accounts and remain sealed;
  actual test-model prompts verify available information. An 83-test allocation,
  coordinator, live and portable-experiment regression run passed.
- Six Playwright scenarios passed, covering search branching, last-draw rejection,
  negative payoffs, contest whole-number inputs/invalid API replies, zero budgets,
  and an earlier punishment allocation. The contest screenshot was inspected.
  The wheel contains 43 templates and 281 cases, including the changed runtime.
  The repository-wide suite was not run.

Thirteenth batch evidence (7 December 2026):

- Common-value auction adds fourteen cases with first/second-price payment,
  deterministic ties independent of arrival, reserve and abstention rules,
  fractional prices, perfect/noisy signals, negative signals, losses and independent
  group-round states. All three bidders share one latent value; independent
  integer signal errors are sampled natively and exposed only to their recipient.
- All fifteen case/roundtrip checks, three integration tests and three Playwright
  scenarios passed. Tests verify sealed bids and private signal views, group
  isolation, exact recovery after lost settlement acknowledgement, and the actual
  prompt and response of a test-model bidder. No runtime change was needed.
- Feedback intentionally reveals the value, winner, price and own payoff, while
  leaving other signals and losing bids hidden. This discrete limited-feedback
  design is not described as replication of the full Kagel-Levin protocol. The
  built wheel contains 44 templates and 295 cases. The repository-wide suite was
  not run.

Fourteenth batch evidence (7 December 2026):

- Added deferred acceptance and serial dictatorship, eleven cases each. Both use
  four applicants, three schools, configurable capacities, strict public priorities,
  private induced values, and an explicit Unmatched option that truncates acceptable
  schools. Native fold/iteration expressions are embedded from the primitive
  reference mechanisms; no registered Python algorithm is needed at execution.
- Added generic fixed-length rank selectors and strict literal-answer validation.
  Roundtrip testing found `QuestionRank(use_code=False)` lost its false flag during
  serialization and reopened with numeric codes. Rank data now preserves both
  explicit settings; legacy data without the flag retains its prior true default.
- All 24 catalog/roundtrip checks, ten matching integration checks and eleven
  rank-contract checks passed. Integration verifies capacities, acceptable outcomes,
  DA blocking-pair conditions, serial priority order, sealing, lost-acknowledgement
  recovery and actual model prompts. Matching ran with an empty algorithm registry.
  Nine existing QuestionRank tests and the earlier 25-test rank/live run passed.
- Four Playwright scenarios passed, including displacement, reverse priority,
  rejecting every school, invalid API rankings and browser duplicate prevention.
  The ranking screenshot was inspected and the instructions split into paragraphs
  with readable priority lists. The final wheel contains 46 templates and 317 cases.
  The repository-wide suite was not run.

Fifteenth batch evidence (7 December 2026):

- Multi-unit auction adds eighteen cases for uniform highest-losing-bid and
  discriminatory pricing, two-unit allocations, deterministic rationing, reverse
  arrival, reserves between grid points, zero/full supply, abstention, losses,
  fractional bid grids and repeated independent groups. A unilateral second-unit
  bid reduction changes the uniform price without changing the bidder's allocation.
  This is a mechanism rehearsal, not a behavioral result.
- A descending native choice table enforces nonincreasing marginal bids before
  intent. Native collection expressions rank all eligible unit bids, allocate
  supply and calculate each bidder's payment and induced surplus. No new runtime
  operator or game-specific implementation was needed.
- All nineteen catalog/roundtrip checks and four integration tests passed.
  Concurrent groups conserve units and payments, views remain private, lost
  settlement acknowledgements recover without duplicate allocation, and actual
  model prompts contain only own private marginal values and the common rules.
- Three Playwright scenarios passed, including rejected increasing/off-grid bids,
  both payment rules, and fractional prices. The marginal-bid form screenshot
  was inspected. The wheel contains 47 templates and 335 cases. The repository-wide
  suite was not run.

Sixteenth batch evidence (7 December 2026):

- Response-gated Dutch auctions add twelve cases: first acceptance, passes before
  purchase, reversed arrivals, declining/free prices, no sale, a single price,
  losses, fractional prices and repeated groups. All thirteen catalog/roundtrip
  checks, five integration tests and five generic completion-policy tests passed.
- The new serialized `first_matching_answer` policy leaves peers active after a
  Pass and supersedes unaccepted work after a Buy. Accepted work still drains
  before successors run. Atomic shared-state guards own the actual allocation.
  Concurrent purchases allocate one item; stale submissions leave no intent;
  lost acknowledgements recover without another sale. An actual EDSL test model
  buys using its own private value and releases waiting human roles.
- Rehearsal discovery exposed an arrival-order bug: an unlisted peer could be
  selected before the declared purchase that would supersede it. The generic
  runner now processes declared ready responses first, retaining missing-answer
  errors for unlisted work that remains actionable.
- Discrete ascending exit auctions add thirteen cases covering progressive exit,
  no sale, simultaneous dropout, cap ties, reverse arrival, fractional prices,
  losses and independent groups. Four integration tests verify sealed choices,
  irreversible exit, deterministic priority, restart after advancing a price,
  and actual model prompt privacy. Three Playwright cases passed.
- Repeated ascending groups initially exceeded the template expansion budget.
  Binding the shared machine definition once with the existing `$let` directive
  preserves the exact expanded native experiment while removing redundant
  expansion. The independent-group case passes after this change.
- Three Dutch Playwright cases passed. One verifies that an untouched bidder's
  open offer is withdrawn through polling and replaced by winner feedback.
  The withdrawn-offer and ascending decision screenshots were inspected.
- Both clocks are explicitly response-gated. They do not implement elapsed-time
  closing or replicate continuous timed-clock incentives. These timing gaps
  remain open rather than being hidden by the template names.

Seventeenth batch evidence (7 December 2026):

- Binarized belief elicitation adds fourteen cases for certain/impossible events,
  signals, priors, zero prizes, independent groups, the first/last draw tickets,
  and the exact last-winning/first-losing boundary. All fifteen catalog/roundtrip
  checks and three integration tests passed, plus three Playwright scenarios.
- The native whole-number allocation contract collects 100 probability points.
  A quadratic score determines winning tickets out of 10,000, and an independent
  draw pays a fixed prize or zero. Every integer percentage report has its exact
  intended lottery probability, with no rounding approximation on that grid.
- Native-machine checks across all 101 reports and 101 beliefs verify that
  truthful grid reporting uniquely maximizes expected winning probability.
  Hidden events and payment draws remain private until submission. Restart
  preserves the ticket and award; another group's form stays unchanged. Actual
  model prompts contain the observed signal and payout rule without hidden draws.
- The catalog now contains 50 data-only templates and 374 deterministic cases.
  Remaining market, labor, signaling and timed-protocol work is still open.

Eighteenth batch evidence (7 December 2026):

- Costly signaling adds thirteen scenarios for high/low types, costly imitation,
  wage ties and reverse arrival, absent offers, zero-wage employment, sunk costs,
  worker/employer losses, fractional wages and costs, zero education/wage grids,
  and repeated groups. All fifteen selected catalog checks passed, along with
  three integration tests and three Playwright scenarios.
- A worker chooses education before two employers submit sealed wage offers.
  The shared-state definition selects the highest offer, calculates sunk cost
  and surplus, and reveals ability only at settlement. Equal observed education
  produces identical employer forms for different hidden types. Another
  employer's submitted wage remains hidden, including from actual model prompts.
- Recovery after a lost settlement acknowledgement preserves the original hire,
  payment and education cost. The entire protocol uses existing native data
  expressions, multiple-choice/numerical questions and workflow barriers.
- The catalog now contains 51 templates and 387 deterministic cases. This batch
  does not add timed clocks, asset markets or real-effort work protocols.

Nineteenth batch evidence (7 December 2026):

- Static quadratic resource allocation adds thirteen cases, including outside-only
  and resource-only allocations, the default efficient/Nash profiles, unequal
  effort, reverse arrivals, zero endowments/returns, fractional production
  coefficients and independent groups. Fourteen catalog/roundtrip checks, four
  integration tests and three Playwright cases passed.
- Native-machine tests verify the default Nash profile against every unilateral
  integer deviation and check group welfare at every feasible aggregate effort.
  Accounting conserves resource output plus outside returns, including zero
  effort. Recovery and model tests preserve sealed choices and group isolation.
- Enlarging the endowment can make production negative at feasible totals. The
  template rejects such configurations before launch; the roundtrip test now
  scales the production intercept when increasing this template's endowment.
- Percentage punishment adds twelve scenarios for nonlinear per-recipient cost,
  exactly ten/above-ten received points, costs after sanctions, zero endowments,
  free/custom punishment, fractional contributions and repeated groups. Thirteen
  catalog/roundtrip checks, six integration/parameter checks and three Playwright
  cases passed. The choice-table screenshot was inspected.
- Full incoming sanctions remove first-stage income but never erase sending
  costs: the all-ten-points case settles at minus ninety tokens per player.
  Incoming sanctions remain unattributed; late-stage recovery cannot deduct them
  twice. Model prompts see contributions and the cost schedule, not other
  players' sealed point assignments.
- A broader regression run covering the 48-template catalog through Dutch
  auctions plus workflow contracts and authoring passed all 487 tests. The five
  later templates have their separate catalog, integration and browser checks
  listed above. This is not a repository-wide test claim.

Twentieth batch evidence (7 December 2026):

- Finite-horizon asset markets add sixteen scenarios covering expiry, dividend
  ownership after trade, resale, two trades, ties and reverse arrival, unfunded
  bids, empty inventories, dividend-funded purchases, zero prices, no crossing,
  an empty economy, fractional payments, inventory depletion, independent groups,
  and the clearing-price bounds imposed by rejected eligible orders.
- All seventeen catalog/roundtrip checks, three integration tests and three
  Playwright cases passed. Concurrent groups conserve assets and cash, with cash
  increasing only by common dividends times total outstanding units. Holdings
  and cash persist when participants switch sides. A lost settlement acknowledgement
  recovers without repeating a trade or dividend.
- Models see their own account, the public dividend distribution, horizon and
  market rules, but no other account, sealed quote, seed or future draw. Repeated
  browser cases verify that dividends fund later purchases and that expired
  assets receive no terminal payment.
- Settlement is entirely native collection expressions in one scoped persistent
  machine. The protocol makes one sealed call per period, so continuous timed
  asset trading remains a separate institution rather than an implied feature.
- The catalog now contains 54 templates and 428 deterministic scenarios.

Twenty-first batch evidence (7 December 2026):

- Three timed effort templates add 34 deterministic cases: piece-rate work,
  tournament work, and three-stage compensation choice. Workers independently
  solve a finite common bank of five-number addition problems. Native state
  scores responses, counts attempted/correct items and pays the declared rule.
  Compensation choice compares new performance with opponents' earlier tournament
  scores; it does not silently compare contemporaneous entrants.
- All 37 catalog/roundtrip checks passed in 166.41 seconds. Five integration tests
  cover partial completion, expiry, group isolation, lost score acknowledgement,
  private prior performance and actual model prompts. Three browser scenarios
  cover the two payment rules, selection and independent work through timeout.
- Generic absolute deadlines and scheduled release metadata support these tasks
  and fixed-duration Dutch/ascending auction periods. Early responses cannot
  accelerate a timed price; missed periods catch up after restart. Automatic
  answers retain distinct provenance. A blocked model call cannot delay expiry
  or later overwrite the accepted default. Deadlines continue across downtime.
- Timed continuous double auctions withdraw outstanding orders at expiry and
  preserve completed trades. Automatic closing records a fresh server observation,
  clearly labeled as automatic rather than a participant's prior view. Four timed
  market tests plus deadline/observation regressions passed all 47 selected checks.
  A seven-case final browser run passed in 35.80 seconds; screenshots were inspected.
- A same-timestamp scheduling test exposed dependence on UUID ordering. Coordinator
  reevaluation now follows the validated dependency order, so skipped chains settle
  without requiring an unrelated response or browser refresh.
- Large effort workflows exposed repeated serialization/validation of the same
  machine. Workflow format 5 stores shared native definitions once and uses local
  references. A 172-step compensation workflow shrank from 9,442,585 to 559,300
  serialized bytes. Standalone operations retain inline definitions; old saved
  runs resume with strict content checks. Fresh serialization reflects edits and
  never relies on a process-global identity cache. Eight targeted format tests
  cover invalid references, roundtrips, mutation and legacy run recovery.
- Machine serialization now traverses native fields without the redundant
  `dataclasses.asdict` deep copy. Its output is checked against the prior encoding
  and remains detached from later mutations.

Twenty-second batch evidence (7 December 2026):

- `continuous-asset-market` adds fifteen deterministic cases for hold-to-expiry,
  resting bids/asks, same- and later-period resale, price/time priority, cancellation,
  insufficient cash/inventory, dividend-funded purchases, zero/fractional prices,
  finite action caps and independent groups. All sixteen catalog/roundtrip checks
  passed in 146.93 seconds.
- Four integration tests and one four-browser test passed. Two simultaneous buyers
  cannot acquire the same offered unit. Trades conserve cash and units; common
  dividends increase cash by the dividend times outstanding units. Closing pays
  current holders, carries portfolios forward, and never pays twice after a lost
  acknowledgement. Model prompts include public quotes and own accounts while
  withholding other accounts, seed and future draws.
- Each period has a common Ready barrier, absolute deadline and finite action cap.
  The entire matching, resale, dividend and settlement mechanism is a native
  serialized machine, with independent participant action chains. No game-specific
  Python callback, route or algorithm registration was added.
- Rehearsal exposed an action-chain condition that could reopen a later slot after
  Finish. The template now requires the preceding slot to be completed and its
  answer to continue trading. Every scenario checks that trailing slots stay skipped.

## Final coverage audit

| Family | Implemented treatments |
| --- | --- |
| Social preferences | Dictator, ultimatum, impunity, trust, gift exchange, third-party punishment |
| Social dilemmas | Linear and threshold public goods, linear and percentage targeted punishment, renewable and static quadratic common-pool resources, volunteer's dilemma |
| Matrix games | Prisoner's dilemma, stag hunt, chicken, battle of the sexes, matching pennies |
| Coordination | Minimum/median effort, beauty contest, market entry, traveler's dilemma |
| Bargaining | Nash demand and finite alternating offers with discount/disagreement rules |
| Auctions | First/second price, all-pay, procurement, common value, multi-unit uniform/discriminatory, discrete ascending exit and descending first-acceptance; both clock auctions offer fixed-duration periods |
| Markets | Cournot, Bertrand, posted offer, sealed call market, continuous double auction with optional deadline, sealed and timed continuous finite-horizon asset markets |
| Information | Cheap talk, costly signaling, cascades, Bayesian signals/posterior elicitation, quadratic and binarized beliefs, peer prediction |
| Individual choice | Risk/time multiple-price lists, Allais, Ellsberg, BDM, sequential search |
| Competition and labor | Tullock, timed real-effort piece rate/tournament, private compensation choice against prior scores |
| Matching | Deferred acceptance and serial dictatorship with capacities |

All 58 templates ship as JSON data with parameter contracts, declared information
policies, sources, limitations and saved responses/outcome checks. Adding a template
does not require changing the generic executor. Test-model calls verify software
behavior and prompt exposure; deterministic rehearsals do not establish human or
AI behavioral validity. Browser clocks are exercised with controlled server time.

Deployment boundaries remain explicit: the local live runtime implements timers
and live observations, while current batch/simulation/Humanize adapters reject
unsupported capabilities. No coopr deployment or server changes were made. Hosted
session admission, participant replacement, pauseable clocks, payment delivery and
production operational policies remain separate integration work. Ready/feedback
stages without deadlines can still wait for absent participants. Timed price grids,
finite action/problem caps, tie rules and early closing are disclosed treatments.

## Final verification and package audit

- The complete workflow suite (collected before the final continuous-asset files)
  ran 1,044 tests: 945 passed, 97 opt-in browser tests skipped, and two old format
  version assertions failed. Those assertions now verify version 5 plus legacy
  inline export, and both corrected tests passed. No runtime failure remained.
- The continuous-asset addition separately passed sixteen catalog/roundtrip tests,
  four integration tests and one opt-in four-browser scenario. All 480 bundled
  mechanism rehearsals have therefore executed successfully across these runs.
- The complete shared-state suite passed 735 tests with 52 PostgreSQL-dependent
  tests skipped. This is workflow/shared-state verification, not a claim that the
  entire EDSL repository suite ran. The environment emitted an unknown `env`
  pytest configuration warning; literal-template tests also emitted their expected
  rendering/escaping warnings.
- The final timed browser subset passed all seven cases, followed by the additional
  continuous-asset browser case. Earlier template-specific browser evidence is
  recorded in the batches above. Screenshots of the asset book and timed waiting
  screens were inspected.
- A wheel was built and byte-checked against all 58 source JSON templates (480
  cases) and the new/changed runtime modules. Its extracted package, invoked from
  outside this checkout, listed 58 templates and completed the same-period resale
  rehearsal: sixteen completed items, 28 checks, one final-state check and zero
  model calls. Both CLI responses had `status: ok` and no warnings.
- `git diff --check` passes. No paid behavioral experiment, hosted deployment,
  participant notification or payment was performed during this verification.
