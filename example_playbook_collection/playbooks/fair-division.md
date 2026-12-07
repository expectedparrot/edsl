# Allocate assets or costs under a fairness criterion

Design an allocation when participants value items or bear costs differently and need an explicit fairness guarantee.

Clarify whether the objects are divisible goods, indivisible goods, chores, or shared costs. Determine what each participant values, which constraints are binding, and how valuations will be collected. Pick a criterion suitable for the problem and explain it in participant language. Ariel supports allocation and checks.

For splitting indivisible equipment between teams, exact envy-freeness may be impossible. If the agreed criterion is envy-freeness up to one good, test every ordered pair of teams. Using the first team's valuations, check whether it already weakly prefers its own bundle or would do so after removing some one good from the other's bundle.

Return the allocation, which constraints were checked, and the evidence for any fairness claim. Collect reactions separately if desired. A participant may dislike an allocation that satisfies the stated mathematical criterion.
