---
name: edsl-collections
description: Build, inspect, and publish EDSL Collections that group Expected Parrot objects by typed UUID reference.
tags: [edsl, collections, expected-parrot]
---

# Collections

A Collection stores ordered (type, UUID) references. Member contents, revisions and access permissions remain independent. `ep collections metadata` resolves current metadata for accessible members.

```bash
ep collections create --name "Study materials" --purpose "Survey and prompt" --output materials.ep
ep collections add materials.ep "$SURVEY_UUID" --type survey
ep collections add materials.ep "$PROMPT_UUID" --type prompt
ep collections show materials.ep
ep push materials.ep --alias study-materials --visibility private
```

Use member UUIDs from the object receipts. `collections remove` removes a typed reference. `collections from-search` captures one result page. Check pagination before treating the collection as complete.

Clone by collection UUID or owner/alias and update with `ep pull`. Public collection visibility exposes references and grants no member permissions. See `edsl:edsl-object-publishing`.
