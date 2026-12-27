---
name: edsl-object-publishing
description: Persist EDSL objects and use the EDSL CLI to push, inspect, share, update, and pull remote objects.
tags: [edsl, reference]
---

# Publish or edit a saved object

`ep push object.ep` records the remote UUID in the package. Set `--alias`, `--description` and `--visibility private|unlisted|public` at upload. Without `--alias`, the name comes from the file name, or from `--name` for a human survey, plus random characters. The signed-in user's own content is listed at `/content` and human surveys at `/home/human-surveys` on the Expected Parrot site. There is no `/content/USERNAME` page. Use `ep inspect` for local contents and `ep metadata` for remote metadata.

Keep surveys with shared state in EDSL. The visual Builder refuses them. For a compatible survey, `ep edit survey.ep` pushes the survey and opens its collaborative editor. Use `--no-browser` for the editor URL and `ep pull survey.ep` after collaborators save.

Check access with `ep shared object.ep`. An ownership transfer outside your organization stays pending until accepted.

[Metadata, visibility, sharing, ownership transfer and retrieval commands](references/remote-object-commands.md)
