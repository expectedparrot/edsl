"""Shared catalog for ep surveys randomization-guides and ep skills search."""

_RANDOMIZATION_GUIDES = {
    "shuffled-choice-labels": ("edsl-surveys", "Shuffle choices with repeating labels"),
    "page-slots": ("edsl-surveys", "Sample one prompt between two shuffled ratings"),
    "shuffled-follow-ups": ("edsl-surveys", "Keep each follow-up with its screener as the blocks move"),
    "live-loop-rows": ("edsl-surveys", "Shuffle repeated pages and reveal a follow-up on the same page"),
    "all-loop-ratings": ("edsl-surveys", "Shuffle rating pages and follow up only if every score is zero"),
    "group-rank": ("edsl-surveys", "Shuffle cards then rank them within named groups"),
    "conditional-matrix-rows": ("edsl-surveys", "Shuffle only the matrix rows with names entered earlier"),
    "matrix-write-ins": ("edsl-surveys", "Shuffle rating rows with a write-in beside Other"),
    "matrix-rows": ("edsl-surveys", "Shuffle days in an activity grid and keep Tuesday second"),
    "nested-randomizers": ("edsl-surveys", "Show two topics and sample drinks only inside the products topic"),
    "randomized-endings": ("edsl-surveys", "Shuffle a stop with two optional sections"),
    "moving-quotas": ("edsl-shared-state", "Keep a quota check with its shuffled section"),
    "mixed-nested-draws": ("edsl-shared-state", "Balance the outer draw and take a uniform sample inside one section"),
    "balanced-randomizers": ("edsl-shared-state", "Balance both draws across respondents"),
    "distinct-rounds": ("edsl-shared-state", "Draw a different show each round with one balanced and one uniform draw"),
    "stratified-randomizers": ("edsl-shared-state", "Balance offers independently within each store"),
    "eligible-randomizers": ("edsl-shared-state", "Balance reviews only among services each shopper used"),
    "eligible-by-group": ("edsl-shared-state", "Balance eligible services separately within each store"),
    "assigned-block-fields": ("edsl-surveys", "Pick one block and save its code after the questions"),
    "field-shuffles": ("edsl-surveys", "Shuffle two assignments before deciding whether to draw an upgrade"),
}


# Additional search terms for concepts that have several common names.
_GUIDE_TERMS = {
    "shuffled-choice-labels": "duplicate identical option wording label",
    "page-slots": "fixed position page slot anchor instruction",
    "shuffled-follow-ups": "paired dependent followup together screener linked",
    "live-loop-rows": "loop merge current iteration same page live immediate reactive reveal",
    "all-loop-ratings": "loop merge all slider rating score equal every match zero",
    "group-rank": "card sort placement pile drag drop ranking",
    "conditional-matrix-rows": "conditional visible entered previously named roster",
    "matrix-write-ins": "matrix writein write text box field other row",
    "matrix-rows": "matrix row grid fixed position pin",
    "nested-randomizers": "nested inner outer subblock block section within inside level choose",
    "randomized-endings": "exit ending termination finish random position",
    "moving-quotas": "quota check gate stop limit full shuffled section",
    "mixed-nested-draws": "mixed nested inner outer uniform uniformly independently topic drink product",
    "balanced-randomizers": "balanced evenly present equal exposure allocation",
    "distinct-rounds": "without replacement distinct repeat round unique",
    "stratified-randomizers": "stratified stratum site city region group subgroup treatment separately",
    "eligible-randomizers": "screen eligible used selected",
    "eligible-by-group": "eligible stratified group subgroup site city region separately",
    "assigned-block-fields": "record assigned embedded data save block code",
    "field-shuffles": "embedded field assignment before conditional draw",
}


def _design_terms(query):
    # Counts and connective words should not outrank a design term like "cards".
    ignored = set("one two both each within up on then when only before after keep show".split())
    return {query.stem(w) for w in query.keywords - ignored}


def _mixed_draw_terms(query, terms):
    """Recognize a second random sample, keeping random ordering separate."""
    balance = {query.stem("balance"), query.stem("evenly")}
    if not terms & balance:
        return None
    if terms.intersection(map(query.stem, ("uniform", "uniformly", "mixed"))):
        return terms.intersection(map(query.stem, ("evenly", "present")))
    # Require an outer allocation followed by a sampling verb and an
    # indication of nesting. A single balanced draw can also be random.
    words = [query.stem(w) for w in query.words]
    outer = set(map(query.stem, ("block", "section", "topic", "outer")))
    inner = set(map(query.stem, ("within", "inside", "each", "inner", "per")))
    sampling = set(map(query.stem, ("sample", "select", "choose", "draw", "pick")))
    for i, word in enumerate(words[:-1]):
        if (
            word in {query.stem("randomly"), query.stem("random")}
            and words[i + 1] in sampling
            and outer.intersection(words[:i])
            and inner.intersection(words[i + 2:])
            and balance.isdisjoint(words[i:])
        ):
            return terms.intersection(
                {word, words[i + 1], *outer, *inner, *balance, query.stem("present")}
            )
    return None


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
    ranked = []
    for guide in guides:
        # A mixed design needs evidence of both policies. Otherwise
        # ordinary nested samples and fully balanced draws are better fits.
        extra_terms = set()
        if guide["design"] == "mixed-nested-draws":
            extra_terms = _mixed_draw_terms(query, terms)
            if extra_terms is None:
                continue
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
    if not any(search.stem(word) in search.stems for word in triggers):
        return None
    guides = guides_for_brief(search.text)
    if not guides:
        return None
    best = guides[0]
    matched = {search.stem(term) for term in best["matched_terms"]}
    if len(matched) >= 3 and len(matched) * 2 >= len(_design_terms(search)):
        return best
    return None
