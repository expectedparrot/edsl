"""Shared catalog for ep surveys randomization-guides and ep skills search."""

_RANDOMIZATION_GUIDES = {
    "picture-options": ("edsl-surveys", "Sample picture options and ask why one image was chosen"),
    "sampled-options": ("edsl-surveys", "Sample three answer options and branch on the selected choice"),
    "eligible-loop-sample": ("edsl-surveys", "Sample two drinks from the drinks checked earlier"),
    "shuffled-budgets": ("edsl-surveys", "Shuffle rows in a fixed budget"),
    "shuffled-choice-labels": ("edsl-surveys", "Shuffle choices with repeating labels"),
    "fixed-section-endings": ("edsl-surveys", "Shuffle sections and questions within each section but keep the comment last"),
    "page-slots": ("edsl-surveys", "Sample one prompt between two shuffled ratings"),
    "last-eligible-page": ("edsl-surveys", "Save the last eligible page in a shuffled survey"),
    "shuffled-timer-slots": ("edsl-surveys", "Follow a timer through shuffled page slots"),
    "first-eligible-section": ("edsl-surveys", "Ask a shared question once in the first eligible shuffled section"),
    "between-blocks": ("edsl-surveys", "Show a break between two shuffled sections"),
    "shuffled-follow-ups": ("edsl-surveys", "Keep each follow-up with its screener as the blocks move"),
    "shuffle-exits": ("edsl-surveys", "Skip the rest of a block before shuffled sections"),
    "sampled-thresholds": ("edsl-surveys", "Compare a bid to a random price"),
    "integer-routes": ("edsl-surveys", "Draw a random integer and route people to shuffled blocks"),
    "visit-pipes": ("edsl-surveys", "Shuffle visits and repeat a name from the previous page of each visit"),
    "live-loop-rows": ("edsl-surveys", "Shuffle repeated pages and reveal a follow-up on the same page"),
    "all-loop-ratings": ("edsl-surveys", "Shuffle rating pages and follow up only if every score is zero"),
    "image-cards": ("edsl-surveys", "Shuffle picture cards and follow up on the top ranked image"),
    "group-rank": ("edsl-surveys", "Shuffle cards then rank them within named groups"),
    "selected-matrix-rows": ("edsl-surveys", "Shuffle matrix rows based on earlier checkbox selections"),
    "conditional-matrix-rows": ("edsl-surveys", "Shuffle only the matrix rows with names entered earlier"),
    "message-exposure": ("edsl-surveys", "Sample pages and follow up if a repeated message was shown"),
    "numeric-row-counts": ("edsl-surveys", "Shuffle ratings and count matching rows for a follow-up"),
    "matched-rows": ("edsl-surveys", "Shuffle rating rows and repeat the same order on follow-up pages"),
    "numeric-rows": ("edsl-surveys", "Shuffle numeric rows and show a running total"),
    "matrix-write-ins": ("edsl-surveys", "Shuffle rating rows with a write-in beside Other"),
    "matrix-rows": ("edsl-surveys", "Shuffle days in an activity grid and keep Tuesday second"),
    "screened-draws": ("edsl-surveys", "Screen respondents before drawing a random arm"),
    "numeric-draws": ("edsl-surveys", "Compare two bids and draw one eligible block"),
    "conditional-arm-shuffles": ("edsl-surveys", "Assign one arm and shuffle its eligible pages"),
    "nested-shuffles": ("edsl-surveys", "Shuffle sections and the questions inside each section"),
    "nested-randomizers": ("edsl-surveys", "Sample topics and then sample questions inside selected topics"),
    "randomized-endings": ("edsl-surveys", "Shuffle a stop with two optional sections"),
    "moving-quotas": ("edsl-shared-state", "Keep a quota check with its shuffled section"),
    "balanced-section-shuffles": ("edsl-shared-state", "Balance topics and shuffle all questions within each topic"),
    "mixed-nested-draws": ("edsl-shared-state", "Balance the outer draw and take a uniform sample inside one section"),
    "treatment-scales": ("edsl-shared-state", "Balance offers and reuse the assigned treatment in the passage and matrix labels"),
    "balanced-arms": ("edsl-shared-state", "Assign treatments evenly across respondents"),
    "balanced-randomizers": ("edsl-shared-state", "Balance both draws across respondents"),
    "interleaved-rounds": ("edsl-shared-state", "Shuffle rounds from independent story pools without repeats"),
    "distinct-rounds": ("edsl-shared-state", "Draw a different show each round with one balanced and one uniform draw"),
    "eligible-block-samples": ("edsl-shared-state", "Balance up to two eligible blocks per respondent"),
    "balanced-question-samples": ("edsl-shared-state", "Balance two of five questions and shuffle their order"),
    "quota-fallback": ("edsl-shared-state", "Balance assignments then switch arms when a quota is full"),
    "quota-filtered-draws": ("edsl-shared-state", "Balance assignments only among arms with open quotas"),
    "stratified-images": ("edsl-shared-state", "Balance images within each store and reuse the selected image"),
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
    "picture-options": "photo graphic logo symbol pictures shuffle randomize subset draw answer choices choose selection",
    "sampled-options": "subset random draw choices options multiple choice display question pool without replacement follow",
    "eligible-loop-sample": "loop merge subset draw eligible checkbox selected ticked picked products follow questions names entered form",
    "shuffled-budgets": "constant sum allocation amount allocate divide split percentage points options random order",
    "shuffled-choice-labels": "duplicate identical option wording label",
    "fixed-section-endings": "fixed last final comment closing prompt anchor shuffle section",
    "page-slots": "fixed position page slot anchor instruction",
    "last-eligible-page": "final record code visited shown section block assignment embedded field randomize order",
    "shuffled-timer-slots": "passive time timing randomize clock move track question group placement",
    "first-eligible-section": "block repeat repeated prompt avoid duplicate randomize selected qualifying only",
    "between-blocks": "pause intermission whichever first block comes precedes randomize",
    "shuffled-follow-ups": "paired dependent followup together screener linked retry second attempt wrong assigned quiz",
    "shuffle-exits": "end exit remaining questions followups resume continue next randomized order",
    "sampled-thresholds": "bid random threshold cutoff price compare numerical answer offer amount sampled draw branch",
    "integer-routes": "integer ticket number threshold ranges route random id skip logic branch split unequal odds ratio loop pages",
    "visit-pipes": "loop merge shuffle row block follow up pipe piping answer text entered submitted earlier reuse next",
    "live-loop-rows": "loop merge current iteration same page live immediate reactive reveal",
    "all-loop-ratings": "loop merge all slider rating score equal every match zero",
    "image-cards": "photo image picture symbol card sort rank position first placement pile",
    "group-rank": "card sort placement pile drag drop ranking",
    "selected-matrix-rows": "grid selected unselected checked unchecked picked choices rated filter ticked cell recode",
    "conditional-matrix-rows": "conditional visible entered previously named roster",
    "message-exposure": "displayed exposure notice stimulus copy continued seen message",
    "numeric-row-counts": "tally count matching numerical slider threshold followup",
    "matched-rows": "repeat same order matched synchronized follow-up slider displayed rows ratings paired",
    "numeric-rows": "numerical number numeric boxes sum total units row input",
    "matrix-write-ins": "matrix writein write text box field other row",
    "matrix-rows": "matrix row grid fixed position pin",
    "screened-draws": "shared same common eligibility condition gate skip assign pick choose block treatment lottery",
    "numeric-draws": "compare two numerical answer amount bid price draw one eligible block shuffle qualifying section",
    "conditional-arm-shuffles": "conditional gated optional question section block pick choose select random order treatment",
    "nested-shuffles": "shuffle random order group block topic section item question",
    "nested-randomizers": "nested inner outer subblock block section within inside level choose drinks products",
    "randomized-endings": "exit ending termination finish random position",
    "moving-quotas": "quota check gate stop limit full shuffled section",
    "balanced-section-shuffles": "shuffle order every all item question",
    "mixed-nested-draws": "mixed nested inner outer uniform uniformly independently topic drink product",
    "treatment-scales": "arm condition evenly assignment stimulus vignette prompt text wording column rating grid scale endpoint pipe",
    "balanced-arms": "balance assign evenly arm treatment screen eligibility participant",
    "balanced-randomizers": "balanced evenly present equal exposure allocation",
    "interleaved-rounds": "interleave separate pool story multiple histories draw embedded field descriptor",
    "distinct-rounds": "without replacement distinct repeat round unique",
    "eligible-block-samples": "eligible conditional multiple subset several sample draw arm section block fewer pool",
    "balanced-question-samples": "balance evenly present select sample shuffle order questions items exposure bank page",
    "quota-fallback": "quota full fill fallback switch route reassign reroute assignment block arm balance treatment transfer",
    "quota-filtered-draws": "quota eligible limit full completion group block arm treatment draw open remaining filter exclude allocate",
    "stratified-images": "stratified stratum strata site city region country group subgroup separately assign evenly picture photo poster graphic stimulus",
    "stratified-randomizers": "stratified stratum strata site city region country group subgroup treatment separately assign evenly",
    "eligible-randomizers": "screen eligible used selected",
    "eligible-by-group": "eligible stratified group subgroup site city region country separately",
    "assigned-block-fields": "record assigned embedded data save block code",
    "independent-samples": "separate draw allocator independently subset flag",
    "shuffled-page-fields": "page block hidden embedded data literal write",
    "field-shuffles": "embedded field assignment before conditional draw",
}


_STRATA = ("stratified", "stratum", "strata", "site", "city", "region", "country", "store", "group", "subgroup", "separate")
_PEOPLE = ("participant", "respondent", "person", "people", "shopper", "visitor")


def _design_terms(query):
    # Counts and connective words should not outrank a design term like "cards".
    ignored = set("one two both each within up on then when only before after keep show".split())
    return {query.stem(w) for w in query.keywords - ignored}


def _common_screen(words, stem, arms, assignment):
    """Is the person screened before the draw, or do individual arms qualify?"""
    eligible = stem("eligible")
    pairs = set(zip(words, words[1:]))
    if any((eligible, arm) in pairs or (stem("each"), arm) in pairs for arm in arms):
        return False
    if any((eligible, stem(person)) in pairs for person in _PEOPLE):
        return True
    content = [w for w in words if w not in {"a", "the"}]
    if (stem("pass"), stem("screener")) in zip(content, content[1:]):
        return True
    if set(words) & {stem("same"), stem("shared"), stem("common")}:
        return True
    # “Assign before shuffling eligible pages” places the condition after
    # assignment. Require a screen, a sequencing word, then the draw.
    for i, word in enumerate(words):
        if word in {stem("before"), "then", "first"} and assignment.intersection(words[i + 1:]):
            if {stem("screen"), stem("screener"), stem("eligibility")}.intersection(words[:i]):
                return True
    return False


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
    if (terms & stems("quota") and terms & stems("switch", "reassign", "fallback", "reroute")
            and terms & (balance | outer | stems("assign", "assignment", "arm", "treatment"))):
        return "quota-fallback", terms & (balance | outer | stems("quota", "arm", "full", "fallback"))
    # Read the requested count before the pool size in "two of five".
    counts = {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"}
    count = next((w for w in query.words if w in counts or w.isdecimal()), None)
    subset = terms & stems("several", "multiple", "subset")
    # Count the choices displayed in a question, separately from the
    # number a person may select or the number of questions drawn.
    options = stems("option", "choice")
    if terms & options and not terms & (balance | stems("matrix", "grid", "loop", "checkbox")):
        draws = stems("sample", "subset", "draw")
        displays = stems("show", "display", "present")
        if count and random in terms and not terms & stems("order", "shuffle"):
            draws |= displays
        units = outer | items | options | stems("page", "bank", "row")
        # In “sample four questions and shuffle choices” the first
        # sampling unit after the verb is questions.
        if any(
            next((unit for unit in words[i + 1:] if unit in units), None) in options
            for i, verb in enumerate(words) if verb in draws
        ):
            context = options | draws | stems("random", "answer", "question", "branch", "pool")
            if count:
                context.add(count)
            return "sampled-options", terms & context
    if (terms & (outer | stems("arm")) and terms & sampling and not terms & balance
            and terms & stems("eligible", "qualifying") and terms & stems("compare", "higher", "lower")
            and terms & stems("numeric", "numerical", "bid", "amount", "price")):
        return "numeric-draws", terms & (outer | sampling | stems(
            "compare", "eligible", "qualifying", "numeric", "numerical", "bid", "amount", "price"
        ))
    # Several eligible blocks share one reservation. A single eligible arm
    # with a shuffle inside it needs a different design.
    if terms & balance and terms & stems("eligible", "qualifying") and terms & (outer | stems("arm")):
        limit = ("up", "to") in zip(query.words, query.words[1:])
        if count not in ("one", "1") and (subset or limit or (count and "of" in words)):
            return "eligible-block-samples", terms & (balance | audience | outer | sampling | stems("eligible"))
    # A question bank can move as a whole. Distinguish balancing its
    # questions from balancing which sections a respondent receives.
    if terms & balance and terms & items and not terms & stems("eligible", "nested", "arm"):
        pairs = set(zip(words, words[1:]))
        shuffled_section = any((query.stem("shuffle"), noun) in pairs for noun in outer)
        balanced_items = any((verb, noun) in pairs for verb in balance for noun in items)
        bank = any((noun, query.stem("bank")) in pairs for noun in items)
        if (bank and not terms & outer) or (
            shuffled_section and (balanced_items or bank)
            and sum(w in balance for w in words) == 1
        ):
            return "balanced-question-samples", terms & (balance | items | outer | stems("shuffle", "bank"))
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
        if (terms & items and count not in ("one", "1", "0")
                and (subset or (count and ("of" in words or terms & sampling)))):
            return "balanced-question-samples", terms & (balance | items | sampling | audience)
    if not terms & balance:
        # Distinguish a gate on the draw from gates on individual pages
        # inside the chosen arm. A sample of pages is a third design.
        arm = outer | stems("arm", "treatment", "group")
        page = items | stems("page")
        gates = stems("eligible", "conditional", "gated", "optional")
        # "Pages depending on answers" describes eligibility within an arm.
        # Require both words to avoid confusing answer order with page order.
        if (stems("depend", "answer") <= terms
                and page.intersection(words[:words.index(query.stem("depend"))])):
            gates |= stems("depend")
        assignment = sampling | stems("assign", "allocate", "chosen", "split")
        if terms & stems(*_PEOPLE) and random in terms:
            assignment.add(random)
        screen = stems("screen", "screener", "eligibility", "condition", "gate")
        # A brief may specify the lottery without naming its arms.
        # A draw of questions or options is a different sampling unit.
        lottery = (query.stem("draw") in terms and terms & stems("uniform", "random")
                   and not terms & (page | stems("row", "choice", "option", "card")))
        if ((terms & arm or lottery) and terms & assignment and terms & screen
                and _common_screen(words, query.stem, arm, assignment)):
            return "screened-draws", terms & (arm | screen | assignment | audience | stems("pass", "uniform"))
        if (terms & arm and terms & page and terms & gates and terms & assignment
                and (query.stem("shuffle") in terms or {random, query.stem("order")} <= terms)):
            boundary = next(i for i, w in enumerate(words) if w in arm)
            if gates.intersection(words[boundary + 1:]) and not sampling.intersection(words[boundary + 1:]):
                hit = arm | page | gates | assignment | audience | stems("shuffle", "order", "control")
                return "conditional-arm-shuffles", terms & hit
        if (terms & stems("arm", "treatment") and terms & assignment and random in terms
                and not terms & (gates | screen | page | stems("shuffle", "order"))):
            return "assigned-block-fields", terms & (arm | assignment | audience | {random})
        # Drawing from eligible sections requires filtering *before* the
        # limit. "Choose a section, then shuffle eligible pages" instead
        # gates the children and is handled above.
        eligible = stems("eligible", "qualifying")
        # "Choose questions from each eligible section" samples children.
        units = arm | page | options | stems("row", "rating", "prompt")
        if not terms & stems("quota", "matrix", "grid") and any(
            next((w for w in reversed(words[:i]) if w in sampling | units), None) in sampling
            for i, (adj, noun) in enumerate(zip(words, words[1:]))
            if adj in eligible and noun in outer
        ):
            hit = eligible | outer | sampling | page | stems("shuffle", "random", "order")
            return "eligible-loop-sample", terms & hit
        containers = outer | stems("group", "page")
        # Ratings can be standalone prompts on a page. A grid shuffle
        # moves rows within a single question instead.
        if not terms & stems("grid", "matrix", "row"):
            items |= stems("rating", "prompt")
        # Pages can contain items, or themselves move within sections.
        # Never count the same page as both levels of a nested order.
        if terms & (outer | stems("group")) and not terms & items:
            containers -= stems("page")
            items |= stems("page")
        if not (terms & containers and terms & items) or terms & stems("choice", "option", "answer"):
            return None, set()
        # Either level can come first. "Shuffle questions within sections"
        # alone leaves the sections fixed. Look for evidence of both levels.
        actions = stems("shuffle", "random")
        first_item = next(i for i, w in enumerate(words) if w in items)
        first_group = next(i for i, w in enumerate(words) if w in containers)
        # A single verb can govern two orders in reverse nesting order,
        # e.g. "randomize the order of items per group and the order of groups".
        later_order = any(
            w == query.stem("order") and words[i + 1:i + 2] == ["of"]
            and containers.intersection(words[i + 2:i + 4])
            for i, w in enumerate(words) if i > first_group
        )
        parent_action = (
            later_order
            or first_group < first_item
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
            # A closing prompt can belong to each moving page or to the
            # survey as a whole. Only the former needs a fixed slot per page.
            closers = stems("end", "finish", "close")
            if any(
                verb in closers and scope in stems("each", "every")
                and noun in containers and prep == "with"
                for verb, scope, noun, prep in zip(words, words[1:], words[2:], words[3:])
            ):
                return "fixed-section-endings", context | (terms & closers)
            # Ignore articles in "end the survey" and "end of the survey".
            content = [w for w in words if w != "the"]
            ends_survey = any(
                verb in closers and noun == "survey"
                for verb, noun in zip(content, content[1:])
            )
            if ends_survey or ("end", "of", "survey") in zip(content, content[1:], content[2:]):
                return "nested-shuffles", context | (terms & (closers | stems("survey", "comment")))
            ending = terms & stems("last", "final", "end")
            if ending and terms & stems("keep", "fixed", "anchor", "pin", "comment"):
                return "fixed-section-endings", context | ending
            return "nested-shuffles", context
        return None, set()

    # A single reservation can be gated for the whole person. Separate
    # counts per stratum or a changing pool of arms require other recipes.
    strata = stems(*_STRATA, "within")
    if terms & stems("quota") and terms & stems("eligible", "open", "full", "remaining", "exclude"):
        return "quota-filtered-draws", terms & (balance | audience | stems("quota", "assign", "allocate"))
    images = stems("image", "picture", "photo", "poster", "graphic")
    if terms & images and terms & stems(*_STRATA) and not terms & stems("eligible"):
        return "stratified-images", terms & (images | strata | balance | audience)
    arms = stems("treatment", "arm", "offer")
    # A respondent characteristic can partition the counts just as a
    # location can. A treatment "group" alone is an arm, not a stratum.
    locations = stems("country", "region", "city", "site", "store")
    partitions = locations | stems("stratum", "strata", "subgroup", "demographic", "age", "gender")
    # Require a link such as "by age" or "each age bracket". Merely
    # collecting age after assigning a treatment does not split the counts.
    by_partition = any(
        preposition in stems("within", "per", "each", "by", "every") and noun in partitions
        for preposition, noun in zip(words, words[1:])
    )
    by_location = terms & locations and stems("within", "per", "each", "separate").intersection(words)
    if ((by_partition or by_location)
            and terms & (arms | stems("condition"))
            and not terms & (outer | items | stems("nested", "eligible"))):
        hit = balance | partitions | arms | audience | stems(
            "condition", "assign", "allocate", "separate", "present", "group", "bracket"
        )
        return "stratified-randomizers", terms & hit
    # An arm can be the outer section when its pages are shuffled.
    if (terms & arms and terms & (items | stems("page")) and query.stem("shuffle") in terms
            and not terms & stems("eligible", "quota") and not by_partition):
        outer |= arms
        items |= stems("page")
    if (terms & arms and not strata.intersection(words)
            and not terms & (outer | items | stems("round", "nested"))):
        assignment = sampling | stems("assign", "allocate")
        context = terms & (balance | arms | audience | assignment | stems(*_PEOPLE))
        if query.stem("eligible") in terms and not _common_screen(words, query.stem, arms, assignment):
            return "eligible-randomizers", context
        return "balanced-arms", context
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
        # “Randomly show one question from each” also specifies a sample.
        if ((random, query.stem("show")) in pairs and (query.stem("from"), "each") in pairs
                and not stems("all", "every").intersection(child)):
            return "mixed-nested-draws", context | {random}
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
            "sampled-options", "screened-draws", "balanced-arms", "stratified-images", "quota-filtered-draws", "quota-fallback", "eligible-block-samples", "balanced-question-samples",
            "mixed-nested-draws", "balanced-section-shuffles", "nested-shuffles", "fixed-section-endings", "conditional-arm-shuffles", "numeric-draws",
        } and design != policy:
            continue
        if design == "matched-rows" and not (
            terms.intersection(map(query.stem, ("row", "rating", "slider", "slot", "question")))
            and ("same" in query.words or terms.intersection(
                map(query.stem, ("matched", "paired", "repeat", "synchronized", "reuse"))
            ))
        ):
            continue
        if design == "picture-options" and not (
            terms.intersection(map(query.stem, ("image", "picture", "photo", "symbol", "logo", "graphic")))
            and terms.intersection(map(query.stem, ("option", "choice", "answer", "choose")))
            and not terms.intersection(map(query.stem, ("balance", "evenly", "rank", "card", "sort")))
        ):
            continue
        if design == "image-cards" and not (
            terms.intersection(map(query.stem, ("image", "picture", "photo", "symbol")))
            and terms.intersection(map(query.stem, ("card", "sort", "rank", "pile")))
        ):
            continue
        if design == "treatment-scales" and not (
            terms.intersection(map(query.stem, ("balance", "evenly")))
            and terms.intersection(map(query.stem, ("arm", "treatment", "condition", "offer", "stimulus", "vignette")))
            and terms.intersection(map(query.stem, ("scale", "grid", "matrix")))
            and terms.intersection(map(query.stem, ("label", "column", "endpoint", "wording", "pipe", "reuse")))
        ):
            continue
        if design == "shuffle-exits" and not (
            terms.intersection(map(query.stem, ("exit", "skip", "end")))
            and ("before" in query.words or terms.intersection(map(query.stem, ("rest", "remaining", "next", "resume"))))
            and terms.intersection(map(query.stem, ("section", "block")))
            and terms.intersection(map(query.stem, ("shuffle", "randomize")))
        ):
            continue
        if design == "sampled-thresholds" and not (
            terms.intersection(map(query.stem, ("bid", "answer", "amount", "numerical")))
            and terms.intersection(map(query.stem, ("offer", "price", "threshold", "cutoff")))
            and terms.intersection(map(query.stem, ("sample", "random", "draw")))
        ):
            continue
        if design == "integer-routes" and not (
            terms.intersection(map(query.stem, ("integer", "ticket", "number", "threshold", "ratio")))
            and terms.intersection(map(query.stem, ("route", "branch", "split", "skip", "range", "odds")))
            and not terms.intersection(map(query.stem, ("balance", "evenly", "quota")))
        ):
            continue
        if design == "visit-pipes" and not (
            terms.intersection(map(query.stem, ("visit", "loop", "row", "block")))
            and terms.intersection(map(query.stem, ("pipe", "piping", "reuse", "repeat", "submitted", "entered")))
            and terms.intersection(map(query.stem, ("answer", "text", "name", "input")))
            and not terms.intersection(map(query.stem, ("matrix", "grid", "live", "sample", "subset")))
        ):
            continue
        if design == "eligible-loop-sample" and design != policy and not (
            terms.intersection(map(query.stem, ("sample", "subset", "draw")))
            and terms.intersection(map(query.stem, ("checked", "ticked", "checkbox", "selected", "picked", "entered")))
            and terms.intersection(map(query.stem, ("earlier", "checked", "ticked", "checkbox", "loop", "follow")))
            and not terms.intersection(map(query.stem, ("balance", "evenly", "matrix", "grid")))
        ):
            continue
        if design == "shuffled-budgets" and not (
            query.stem("budget") in terms
            or {query.stem("constant"), query.stem("sum")} <= terms
            or (query.stem("points") in terms and terms.intersection(map(query.stem, ("divide", "allocate", "split"))))
        ):
            continue
        if (design == "stratified-randomizers" and design != policy
                and not terms.intersection(map(query.stem, _STRATA))):
            continue
        if design == "shuffled-timer-slots" and not (
            terms.intersection(map(query.stem, ("timer", "timing", "clock")))
            and terms.intersection(map(query.stem, ("shuffle", "randomize", "slot")))
        ):
            continue
        if design == "first-eligible-section" and not (
            terms.intersection(map(query.stem, ("first", "earliest")))
            and terms.intersection(map(query.stem, ("once", "shared", "repeat", "duplicate")))
            and terms.intersection(map(query.stem, ("section", "block", "page")))
        ):
            continue
        if design == "between-blocks" and not terms.intersection(
            map(query.stem, ("break", "pause", "intermission", "whichever", "precedes"))
        ):
            continue
        if design == "selected-matrix-rows" and not (
            terms.intersection(map(query.stem, ("grid", "matrix", "row")))
            and terms.intersection(map(query.stem, (
                "checkbox", "selected", "unselected", "checked", "unchecked", "picked", "selections", "ticked", "cell", "recode",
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


def suggested_guide(search, *, require_policy=False):
    """Use a stricter threshold outside the dedicated randomization catalog."""
    triggers = ("balance", "shuffle", "randomize", "randomly", "randomizer", "subset",
                "draw", "sample", "quota", "loop", "counterbalance")
    even_distribution = any(
        {search.stem(w) for w in phrase} <= search.stems
        for phrase in (("evenly", "present"), ("equally", "often"), ("assign", "evenly"), ("allocate", "evenly"))
    )
    if not even_distribution and not any(search.stem(word) in search.stems for word in triggers):
        return None
    guides = guides_for_brief(search.text)
    if not guides:
        return None
    best = guides[0]
    if require_policy and best["design"] != _nested_policy(search, _design_terms(search))[0]:
        return None
    matched = {search.stem(term) for term in best["matched_terms"]}
    if len(matched) >= 3 and len(matched) * 2 >= len(_design_terms(search)):
        return best
    return None
