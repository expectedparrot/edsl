---
name: edsl-object-publishing
description: Persist EDSL objects and use the EDSL CLI to push, inspect, share, update, and pull remote objects.
tags: [edsl, reference]
---

# Publish or edit a saved object

`ep push object.ep` records the remote UUID in the package. Set `--alias`, `--description` and `--visibility private|unlisted|public` at upload. Use `ep inspect` for local contents and `ep metadata` for remote metadata.

`ep edit survey.ep` pushes the survey and opens its collaborative editor. Use `--no-browser` for the editor URL and `ep pull survey.ep` after collaborators save.

[Metadata, visibility, sharing and retrieval commands](references/remote-object-commands.md)
