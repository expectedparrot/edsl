# Explore groups of opinion profiles

Look for recurring patterns across a battery of ratings and check whether the apparent groups are stable.

Build a respondent-by-item matrix with comparable response scales. Reverse-code oppositely worded items as appropriate, inspect missingness, and decide how to handle incomplete rows. Exclude identifiers from the features. If several models or repetitions answered for the same persona, decide whether a row represents a persona or an interview before clustering. Examine model and missingness patterns before naming a segment. Describe any assumption that treats ordinal steps as equally spaced.

For service priorities, cluster the full set of responses about price, speed, reliability, and help. Compare a few cluster counts and initializations. Project to two dimensions for illustration and report how much variation that view retains. Use item profiles to explain group differences.

Return segment sizes, item profiles, and a stability check under resampling or a different preprocessing choice. If small choices erase a group, report the continuous trade-off you observed and leave the group unnamed.
