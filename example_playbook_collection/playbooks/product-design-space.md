# Generate viable product configurations

Use morphological analysis to generate feasible product configurations, check design constraints and choose contrasting prototypes to test.

## Build the design space

Start before there is a fixed shortlist. Give each design dimension and level a stable ID. Each configuration picks one level per dimension. Include an explicit “none” when a feature is optional. Distinguish physical or contractual exclusions from preferences and untested assumptions. Record each rule, its reason, source and status. A rule may involve several dimensions.

For a refill service, cross glass or plastic containers with shop or mail returns and two deposit levels. There are eight combinations. If the carrier refuses glass, the two glass-by-mail options drop out. A customer's dislike of a high deposit belongs in the evaluation.

## Generate and check options

For a small space, use Python to enumerate the Cartesian product and apply the confirmed rules. Show the counts before and after filtering. Check every surviving combination against every rule. Identify levels that disappeared. If nothing survives, show the conflicting rules and ask which assumption to revisit.

For a large space, draw a reproducible sample with a recorded seed and attempt limit, reject invalid combinations and deduplicate by level IDs. Report sample coverage and gaps. Keep estimated counts separate from exact counts. A failed sampling attempt cannot prove infeasibility.

Choose contrasting feasible bundles. Ask operations and customers to assess the same bundles on explicit criteria, using EDSL for repeated evaluations. Separate simulated responses from observed feedback. Preserve disagreements, identify the most informative next test and explain the shortlist. Use conjoint analysis if the remaining question is preference over levels.

## Save and resume

Read any existing `product-design-space.json` first. Save dimensions, rules, generation settings, selected configurations, judgments and references to any larger output files. Retain the generation script and the previous selections. When a rule changes, regenerate the options, flag newly invalid selections and reuse feedback only for unchanged configurations.
