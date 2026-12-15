"""Shared catalog for ep surveys randomization-guides and ep skills search."""

_RANDOMIZATION_GUIDES = {
    "shuffled-choice-labels": ("edsl-surveys", "Shuffle choices with repeating labels"),
    "page-slots": ("edsl-surveys", "Sample one prompt between two shuffled ratings"),
    "last-eligible-page": ("edsl-surveys", "Save the last eligible page in a shuffled survey"),
    "between-blocks": ("edsl-surveys", "Show a break between two shuffled sections"),
    "shuffled-follow-ups": ("edsl-surveys", "Keep each follow-up with its screener as the blocks move"),
    "live-loop-rows": ("edsl-surveys", "Shuffle repeated pages and reveal a follow-up on the same page"),
    "all-loop-ratings": ("edsl-surveys", "Shuffle rating pages and follow up only if every score is zero"),
    "group-rank": ("edsl-surveys", "Shuffle cards then rank them within named groups"),
    "selected-matrix-rows": ("edsl-surveys", "Shuffle matrix rows based on earlier checkbox selections"),
    "conditional-matrix-rows": ("edsl-surveys", "Shuffle only the matrix rows with names entered earlier"),
    "message-exposure": ("edsl-surveys", "Sample pages and follow up if a repeated message was shown"),
    "numeric-row-counts": ("edsl-surveys", "Shuffle ratings and count matching rows for a follow-up"),
    "numeric-rows": ("edsl-surveys", "Shuffle numeric rows and show a running total"),
    "matrix-write-ins": ("edsl-surveys", "Shuffle rating rows with a write-in beside Other"),
    "matrix-rows": ("edsl-surveys", "Shuffle days in an activity grid and keep Tuesday second"),
    "screened-draws": ("edsl-surveys", "Screen respondents before drawing a random arm"),
    "conditional-arm-shuffles": ("edsl-surveys", "Assign one arm and shuffle its eligible pages"),
    "nested-shuffles": ("edsl-surveys", "Shuffle sections and the questions inside each section"),
    "nested-randomizers": ("edsl-surveys", "Sample topics and then sample questions inside selected topics"),
    "randomized-endings": ("edsl-surveys", "Shuffle a stop with two optional sections"),
    "moving-quotas": ("edsl-shared-state", "Keep a quota check with its shuffled section"),
    "balanced-section-shuffles": ("edsl-shared-state", "Balance topics and shuffle all questions within each topic"),
    "mixed-nested-draws": ("edsl-shared-state", "Balance the outer draw and take a uniform sample inside one section"),
    "balanced-randomizers": ("edsl-shared-state", "Balance both draws across respondents"),
    "interleaved-rounds": ("edsl-shared-state", "Shuffle rounds from independent story pools without repeats"),
    "distinct-rounds": ("edsl-shared-state", "Draw a different show each round with one balanced and one uniform draw"),
    "stratified-randomizers": ("edsl-shared-state", "Balance offers independently within each store"),
    "eligible-randomizers": ("edsl-shared-state", "Balance reviews only among services each shopper used"),
    "eligible-by-group": ("edsl-shared-state", "Balance eligible services separately within each store"),
    "assigned-block-fields": ("edsl-surveys", "Pick one block and save its code after the questions"),
    "independent-samples": ("edsl-shared-state", "Shuffle independent balanced samples and set flags for later questions"),
    "shuffled-page-fields": ("edsl-surveys", "Shuffle pages with a hidden field assignment"),
    "field-shuffles": ("edsl-surveys", "Shuffle two assignments before deciding whether to draw an upgrade"),
}


# Additional search terms for concepts that have several common names.
_GUIDE_TERMS = {
    "shuffled-choice-labels": "duplicate identical option wording label",
    "page-slots": "fixed position page slot anchor instruction",
    "last-eligible-page": "final record code visited shown section block assignment embedded field randomize order",
    "between-blocks": "pause intermission whichever first block comes precedes randomize",
    "shuffled-follow-ups": "paired dependent followup together screener linked retry second attempt wrong assigned quiz",
    "live-loop-rows": "loop merge current iteration same page live immediate reactive reveal",
    "all-loop-ratings": "loop merge all slider rating score equal every match zero",
    "group-rank": "card sort placement pile drag drop ranking",
    "selected-matrix-rows": "grid selected unselected checked unchecked picked choices rated filter ticked",
    "conditional-matrix-rows": "conditional visible entered previously named roster",
    "message-exposure": "displayed exposure notice stimulus copy continued seen message",
    "numeric-row-counts": "tally count matching numerical slider threshold followup",
    "numeric-rows": "numerical number numeric boxes sum total units row input",
    "matrix-write-ins": "matrix writein write text box field other row",
    "matrix-rows": "matrix row grid fixed position pin",
    "screened-draws": "shared same common eligibility condition gate skip assign pick choose block treatment lottery",
    "conditional-arm-shuffles": "conditional gated optional question section block pick choose select random order treatment",
    "nested-shuffles": "shuffle random order group block topic section item question",
    "nested-randomizers": "nested inner outer subblock block section within inside level choose drinks products",
    "randomized-endings": "exit ending termination finish random position",
    "moving-quotas": "quota check gate stop limit full shuffled section",
    "balanced-section-shuffles": "shuffle order every all item question",
    "mixed-nested-draws": "mixed nested inner outer uniform uniformly independently topic drink product",
    "balanced-randomizers": "balanced evenly present equal exposure allocation",
    "interleaved-rounds": "interleave separate pool story multiple histories draw",
    "distinct-rounds": "without replacement distinct repeat round unique",
    "stratified-randomizers": "stratified stratum site city region group subgroup treatment separately",
    "eligible-randomizers": "screen eligible used selected",
    "eligible-by-group": "eligible stratified group subgroup site city region separately",
    "assigned-block-fields": "record assigned embedded data save block code",
    "independent-samples": "separate draw allocator independently subset flag",
    "shuffled-page-fields": "page block hidden embedded data literal write",
    "field-shuffles": "embedded field assignment before conditional draw",
}


def _design_terms(query):
    # Counts and connective words should not outrank a design term like "cards".
    ignored = set("one two both each within up on then when only before after keep show".split())
    return {query.stem(w) for w in query.keywords - ignored}


def _nested_policy(query, terms):
    """Distinguish nested samples, full shuffles and balanced assignments."""
    def stems(*words):
        return set(map(query.stem, words))

    words = [query.stem(w) for w in query.words]
    balance = stems("balance", "evenly")
    if ("equally", "often") in zip(query.words, query.words[1:]):
        balance |= stems("equally")
    outer = stems("block", "section", "topic", "outer")
    inner = stems("within", "inside", "each", "inner", "per")
    sampling = stems("sample", "select", "choose", "draw", "pick")
    items = stems("item", "question")
    random = query.stem("random")
    # Keep these terms specific to a recognized nested design. Otherwise a
    # mention of people or participants could suggest a randomization guide.
    audience = stems("exposure", "across", "people", "respondent", "participant", "often")
    # All categories are visited. No outer allocation selects a category.
    if terms & balance and not terms & (outer | stems("inner", "nested", "eligible")):
        per_category = any(
            w in stems("each", "every", "per") and next_word == query.stem("category")
            for w, next_word in zip(words, words[1:])
        )
        separate_draws = terms & stems("independent", "separate") and (
            terms & sampling or {random, query.stem("order")} <= terms
        )
        if (per_category and terms & items) or (separate_draws and query.stem("within") not in words):
            hit = balance | sampling | items | audience | stems(
                "independent", "separate", "category", "present", "random", "order", "flag"
            )
            return "independent-samples", terms & hit
    if not terms & balance:
        # Eligibility applies to pages inside the chosen arm, not to
        # which arms can be drawn. A sample of pages is a different design.
        arm = outer | stems("arm", "treatment")
        page = items | stems("page")
        gates = stems("eligible", "conditional", "gated", "optional")
        assignment = sampling | stems("assign", "allocate")
        screen = stems("screen", "screener", "eligibility", "condition", "gate")
        if terms & arm and terms & assignment and terms & screen and (
            terms & stems("shared", "same", "common") or "before" in query.words
        ):
            return "screened-draws", terms & (arm | screen | assignment | audience)
        if (terms & arm and terms & page and terms & gates and terms & assignment
                and (query.stem("shuffle") in terms or {random, query.stem("order")} <= terms)):
            boundary = next(i for i, w in enumerate(words) if w in arm)
            if gates.intersection(words[boundary + 1:]) and not sampling.intersection(words[boundary + 1:]):
                return "conditional-arm-shuffles", terms & (arm | page | gates | assignment)
        containers = outer | stems("group")
        if not (terms & containers and terms & items) or terms & stems("choice", "option", "answer"):
            return None, set()
        # Either level can come first. "Shuffle questions within sections"
        # alone leaves the sections fixed. Look for evidence of both levels.
        actions = stems("shuffle", "random")
        first_item = next(i for i, w in enumerate(words) if w in items)
        first_group = next(i for i, w in enumerate(words) if w in containers)
        parent_action = (
            first_group < first_item
            or words[first_group - 1] in sampling
            or any(w in actions | sampling for w in words[first_group + 1:])
        )
        if not parent_action or not (inner.intersection(words) or "their" in words):
            return None, set()
        context = terms & (containers | items | inner | actions | stems("order", "all", "independent"))
        # "Random questions" implies a draw. "Randomize questions"
        # can be a permutation. Stemming alone loses this distinction.
        random_subset = any(
            adj == "random" and noun in items | containers
            for adj, noun in zip(query.words, words[1:])
        )
        subset = sampling | stems("subset")
        if terms & subset or random_subset:
            return "nested-randomizers", context | (terms & subset)
        if terms & actions:
            return "nested-shuffles", context
        return None, set()

    # "Randomly select balanced topics within each region" has only one draw.
    topic = next((i for i, w in enumerate(words) if w in outer), len(words))
    allocation = max(i for i, w in enumerate(words) if w in balance)
    child = words[max(topic, allocation) + 1:]
    context = terms & (balance | outer | inner | items | audience | stems("present"))
    # Two explicit balancing instructions require separate reservations.
    if topic < allocation and balance.intersection(words[:topic]) and items.intersection(words[topic + 1:]):
        return "balanced-randomizers", context
    if (inner | items).intersection(child):
        pairs = set(zip(child, child[1:]))
        # Selecting a subset takes priority if the brief also asks for
        # the chosen questions to be shuffled.
        verbs = sampling.intersection(child)
        if any((random, verb) in pairs for verb in verbs) or (
            verbs and ("at", random) in pairs
        ):
            return "mixed-nested-draws", context | {random} | verbs
        # 'Selected topic' describes the parent, not another sample.
        if query.stem("sample") not in child and (
            query.stem("shuffle") in child or {random, query.stem("order")} <= set(child)
        ):
            return "balanced-section-shuffles", context | ({random} & terms)
    if terms & stems("uniform", "uniformly", "mixed"):
        return "mixed-nested-draws", terms & stems("evenly", "present")
    if stems("outer", "inner") <= terms or ("both" in query.words and query.stem("level") in terms):
        return "balanced-randomizers", terms & stems("outer", "inner", "randomizer", "level", "nested")
    return None, set()


def guides_for_brief(brief):
    """Use the skill searcher's word forms, allowing partial matches."""
    guides = [
        {"design": name, "brief": example, "show_command": guide_command(name)}
        for name, (_, example) in _RANDOMIZATION_GUIDES.items()
    ]
    if brief is None:
        return guides

    from edsl.skills.cli import _SearchQuery, _words

    query = _SearchQuery(brief)
    terms = _design_terms(query)
    policy, policy_terms = _nested_policy(query, terms)
    ranked = []
    for guide in guides:
        design = guide["design"]
        if design in {
            "screened-draws",
            "mixed-nested-draws", "balanced-section-shuffles", "nested-shuffles", "conditional-arm-shuffles",
        } and design != policy:
            continue
        if design == "between-blocks" and not terms.intersection(
            map(query.stem, ("break", "pause", "intermission", "whichever", "precedes"))
        ):
            continue
        if design == "selected-matrix-rows" and not (
            terms.intersection(map(query.stem, ("grid", "matrix", "row")))
            and terms.intersection(map(query.stem, (
                "checkbox", "selected", "unselected", "checked", "unchecked", "picked", "selections", "ticked",
            )))
        ):
            continue
        if design == "last-eligible-page" and not (
            terms.intersection(map(query.stem, ("last", "final")))
            and terms.intersection(map(query.stem, ("page", "section", "block", "field")))
        ):
            continue
        extra_terms = policy_terms if design == policy else set()
        example = guide["brief"]
        words = _words(example + " " + _GUIDE_TERMS[guide["design"]])
        hits = terms.intersection(map(query.stem, words)) | extra_terms
        if hits:
            guide["matched_terms"] = sorted(w for w in query.keywords if query.stem(w) in hits)
            specific = hits.intersection(map(query.stem, _words(_GUIDE_TERMS[guide["design"]])))
            ranked.append((query.text == example.casefold(), len(hits), len(specific), guide))
    ranked.sort(key=lambda row: row[:-1], reverse=True)
    return [row[-1] for row in ranked]


def guide_command(name):
    skill = guide_skill(name)
    return f"ep skills show {skill} --reference references/{name}.md"


def guide_skill(name):
    return _RANDOMIZATION_GUIDES[name][0]


def suggested_guide(search):
    """Use a stricter threshold outside the dedicated randomization catalog."""
    triggers = ("balance", "shuffle", "randomize", "randomly", "randomizer",
                "draw", "sample", "quota", "loop", "counterbalance")
    even_presentation = any(
        {search.stem(w) for w in phrase} <= search.stems
        for phrase in (("evenly", "present"), ("equally", "often"))
    )
    if not even_presentation and not any(search.stem(word) in search.stems for word in triggers):
        return None
    guides = guides_for_brief(search.text)
    if not guides:
        return None
    best = guides[0]
    matched = {search.stem(term) for term in best["matched_terms"]}
    if len(matched) >= 3 and len(matched) * 2 >= len(_design_terms(search)):
        return best
    return None
