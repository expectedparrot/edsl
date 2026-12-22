---
name: edsl-file-trees
description: Use EDSL FileTree to capture Git-backed directories and agent skills, prepare blog posts with thumbnails for collection embeds, export illustrated Markdown, or pass text and image attachments to a vision model through a Scenario.
---

# Capture and restore a directory

```bash
ep file-trees create drafts/post -o post.ep -m "First draft"
ep log post.ep
ep file-trees materialize post.ep --ref HEAD -o preview/post
```

Save outside the source directory. Repeat capture to the same package for another revision. Materialize into a new or empty directory. Text is stored in Git and binary assets are bundled by SHA-256. Repeat `--blob runs/job.json` on each capture to keep selected text opaque. The owner’s remote clone includes history. Other readers receive one commit.

## Prepare a post for a collection

Put each post in its own directory. Keep the original Markdown and image files separate. Before capture, add `drafts/post/filetree.json` alongside `article.md` to control the card on Expected Parrot.

```json
{
  "entry": "article.md",
  "title": "How the study worked",
  "summary": "What we learned from asking the same question twice.",
  "author": "Alex Rivera",
  "published": "2026-09-29",
  "thumbnail": "images/card.webp",
  "cover": "images/cover.webp"
}
```

Use root-relative file paths without a leading slash and a YYYY-MM-DD publication date. Omit fields you do not have. The card prefers the thumbnail, then the cover, then the first local image in the article. A complete title, summary and thumbnail let a blog carousel skip downloading the article.

Capture and materialize as above. Check the entry and images in the restored directory before publishing. Review the whole tree for files you do not want to share. The `hidden` list only changes presentation. Use `edsl:edsl-collections` to set the collection layout and add published post UUIDs in order.

## Export Markdown with figures

```bash
ep file-trees export post.ep --source reports/post.md --output-dir exports/
```

Omit `--source` for a single Markdown source. `--output-dir` produces Markdown, HTML and PDF. Use `-o article.pdf` for one format. Paths in Markdown are relative to the source document. Check `data.referenced_images` against `data.embedded_images.pdf` because raw HTML images can disappear from PDF. Export requires Pandoc, plus XeLaTeX for PDF and Pillow for WebP in PDF.

## Attach a tree to a question

```python
from edsl import FileTree, QuestionFreeText, Scenario

review = QuestionFreeText(question_name="review", question_text="Review {{ files }}")
review.by(Scenario({"files": FileTree.load("post.ep")})).save("review.ep")
```

Only questions that render the tree reference receive its text and attachments. Check relative paths in `data.user_prompt` and file order in `data.attachments` with `ep jobs preview-prompt review.ep review --expect-files N`. [Worked vision example](https://github.com/expectedparrot/edsl/tree/917cbeafe800de427e4b0ee9755d5f524b4e32c5/examples/filetree-vision).

For an agent skill, capture the directory containing `SKILL.md`. `ep inspect` reports its name and description in `data.skill` or flags `INVALID_SKILL_METADATA`.
