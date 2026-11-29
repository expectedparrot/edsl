# Evaluate respondent-level digital twins

Predict held-out answers for the same people using their earlier survey answers. A stable, pseudonymous ID can link a person’s responses across questions.

Begin with authorized respondent-level records and a stable person ID. Separate items for persona construction, tuning, and final evaluation before building profiles. Keep the same person's ID for paired scoring and hide it from the respondent prompt unless the task genuinely needs it. Keep held-out answers and close paraphrases out of model-visible inputs. The Zwill package supports this kind of benchmark.

For a transport survey, build each profile from travel habits, then predict unseen choices. Compare a simple population baseline and, where feasible, a baseline conditioned on the same observed traits. Score the same people on the same items for each method.

Report paired differences, uncertainty at the respondent level, and errors by item. Distinguish predicting one person's preferences from reproducing the sample average. Keep identifying answers out of shared examples.
