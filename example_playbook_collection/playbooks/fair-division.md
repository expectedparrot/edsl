# Allocate assets or costs under a fairness criterion

Design an allocation when participants value items or bear costs differently and need an explicit fairness guarantee.

Clarify whether the objects are divisible goods, indivisible goods, chores, or shared costs. Determine what each participant values, which constraints are binding, and how valuations will be collected. Pick a criterion suitable for the problem and explain it in participant language. Ariel supports allocation and checks.

For splitting indivisible equipment between teams, exact envy-freeness may be impossible. If the agreed criterion is envy-freeness up to one good, check from each team's perspective whether removing a single good from the other team's bundle can eliminate its envy.

Return the allocation, which constraints were checked, and the evidence for any fairness claim. Collect reactions separately if desired. A participant may dislike an allocation that satisfies the stated mathematical criterion.
