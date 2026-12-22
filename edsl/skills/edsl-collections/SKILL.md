---
name: edsl-collections
description: Build, inspect, and publish EDSL Collections that group Expected Parrot objects by typed UUID reference, including responsive blog embeds of FileTree posts.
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

## Embed a row of blog posts

Prepare each post with `edsl:edsl-file-trees`. The post's `filetree.json` supplies its title, excerpt, thumbnail and date. The collection controls the layout. To default to **Blog** on Expected Parrot, set `metadata.embed_style` to `blog` in the collection's `collection.json`. EDSL writes that file when you save the package.

```python
from edsl.collections import Collection

posts = Collection(name="Field Notes", metadata={"embed_style": "blog"})
posts.git.save("posts.ep", message="Create blog collection")
```

For an existing package, load it with `posts = Collection.git.load("posts.ep")`, set `posts.metadata["embed_style"] = "blog"` and call `posts.git.save(message="Use blog layout")`. Other metadata and existing members are preserved. Leave the key out for the standard **Collection** layout. Renaming the collection never selects a layout.

Add each published FileTree UUID from its push receipt. The carousel follows insertion order, so add the newest first for a latest-posts strip.

```bash
ep collections add posts.ep "$NEWER_POST_UUID" --type file_tree
ep collections add posts.ep "$OLDER_POST_UUID" --type file_tree
ep collections show posts.ep
```

Check `data.metadata.embed_style` and `data.items` before publishing. Live embeds read anonymously. The collection and each displayed post must be public or unlisted and password-free.

In **Embed**, choose three cards and **Fill available width**. Leave **Layout** on **Default** to follow the collection, or select **Blog** or **Collection** for just that embed. This README example requests up to three posts and follows the saved layout.

```markdown
![Field Notes](/content/author/field-notes/embed/card?columns=3&width=full)
```

Use the actual owner and alias or the collection UUID. Preview at wide and narrow widths. For sites that block frames, **Static HTML** copies a snapshot. Refresh it manually and remove copied text yourself if access changes.
