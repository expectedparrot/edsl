# Design and audit a row-labeling study

Assign categories to records and assess error, disagreement, and ambiguity before labeling a full dataset.

Give each record a stable ID, identify the input fields raters may see, and hold reference labels out of their prompts. Write category boundaries and examples, including what to do with insufficient evidence. Freeze a pilot with rare and ambiguous cases.

For support tickets labeled billing, delivery, or both, a late parcel with a refund request tests the multi-label policy. Compare independent raters on the pilot. If adjudicated labels exist, report per-class errors against them. Without a reference, report agreement and review disagreements.

Return the versioned rubric, row-level labels keyed to original IDs, unresolved cases, and the pilot error summary. Use the Labeling package if managing repeated runs. When the rubric changes, identify which old labels need reconsideration before combining outputs.
