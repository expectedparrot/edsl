---
name: edsl-object-search
description: Search, inspect, clone, and pull shared EDSL objects through the EDSL CLI.
tags: [edsl, reference]
---

# EDSL remote object search

For the public library, use `ep objects search "research topic" --community --page 1 --page_size 50`. Omit `--community` to search objects you own or that were shared with you. Search matches descriptions. Results include a shareable `url` and, when available, an `alias_url`. Inspect metadata and object type, then use `ep clone <owner>/<alias> --path object.ep` or `ep pull object.ep` as appropriate. `ep inspect` and `ep metadata` expose local package details. Set explicit pagination and use installed CLI help for current filters.

Search and retrieval are EDSL CLI capabilities.

Read a shared questionnaire with `ep surveys show owner/alias`. Its JSON includes question wording, answer choices, and survey rules. For a readable questionnaire, use `ep inspect owner/alias --type Survey --markdown`. Both commands can read the published object directly.
