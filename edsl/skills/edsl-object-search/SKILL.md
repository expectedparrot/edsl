---
name: edsl-object-search
description: Search, inspect, clone, and pull shared EDSL objects through the EDSL CLI.
tags: [edsl, reference]
---

# Find a shared object

```bash
ep objects search "research topic" --community --page 1 --page_size 50
ep surveys show owner/alias
ep clone owner/alias --path object.ep
```

`--community` searches public descriptions. The default scope is owned and shared objects. Results include `url` and sometimes `alias_url`. Read questionnaire wording, choices and rules directly by alias. Use `ep inspect owner/alias --type Survey --markdown` for Markdown, or `ep pull object.ep` to update a local copy.
