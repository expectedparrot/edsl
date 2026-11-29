# Design and audit a row-labeling study

Apply predefined labels to rows such as tickets or documents. Test the rubric on ambiguous cases and evaluate agreement or error against held-back labels.

Give each record a stable ID, identify the input fields raters may see, and hold reference labels out of their prompts. Inspect the header first and preview only allowed columns when preparing blind examples. Write category boundaries and examples, including what to do with insufficient evidence. Keep a representative evaluation sample distinct from a deliberately difficult set of boundary cases. Their error rates answer different questions.

For support tickets labeled billing, delivery, or both, a late parcel with a refund request tests the multi-label policy. Compare independent raters on the pilot. If adjudicated labels exist, report per-class errors against them. Without a reference, report agreement and review disagreements.

Return the versioned rubric, row-level labels keyed to original IDs, unresolved cases, and the pilot error summary. In core EDSL, use one scenario per record and present only the allowed fields to the rater. Join labels to held-back reference data by record ID after prediction. Check one rendered prompt for accidental disclosure before running a batch. When the rubric changes, identify which old labels need reconsideration before combining outputs.
