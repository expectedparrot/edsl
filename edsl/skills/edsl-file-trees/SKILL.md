---
name: edsl-file-trees
description: Use EDSL FileTree to capture Git-backed directories and agent skills, choose how a tree and its embedded object cards appear on Expected Parrot, prepare blog posts with thumbnails for collection embeds, export illustrated Markdown, or pass text and image attachments to a vision model through a Scenario.
---

# Capture and restore a directory

```bash
ep file-trees create drafts/post -o post.ep -m "First draft"
ep log post.ep
ep file-trees materialize post.ep --ref HEAD -o preview/post
```

Save outside the source directory. Repeat capture to the same package for another revision. Materialize into a new or empty directory. Text is stored in Git and binary assets are bundled by SHA-256. Repeat `--blob runs/job.json` on each capture to keep selected text opaque. The owner’s remote clone includes history. Other readers receive one commit.

## Present a tree on Expected Parrot

Expected Parrot opens a tree on its write-up. It uses the root `README.md`, then `SKILL.md`, then the first Markdown file at the root. To choose the write-up and the files listed beside it, add a root `filetree.json` before capture.

```json
{
  "entry": "report.md",
  "title": "Transit study",
  "summary": "Survey, panel and results for the commuter study.",
  "cover": "figures/cover.png",
  "featured": ["data/results.csv", "figures/"],
  "hidden": ["scratch/", "notes.txt"]
}
```

Use root-relative paths without a leading slash. End a folder path with `/`. Each `featured` path is listed first and can come from a hidden folder. The `hidden` list only changes presentation, and readers can still open hidden files.

To show a live card for a published object, put an image-style reference on its own line in the write-up.

```markdown
![Survey](/content/author/transit-survey/embed/card)

![Commuter panel](/content/author/commuter-panel/embed/card)
```

Use the actual owner and alias or the object UUID. Cards read anonymously, so each referenced object must be public or unlisted and password-free. Otherwise readers see a fallback. A document shows up to 12 live cards and turns further references into links. To embed a tree on another page, choose **Article** for its write-up or **Explorer** for its files in its **Embed** menu.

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

Omit `--source` for a single Markdown source. `--output-dir` produces Markdown, HTML and PDF. Use `-o article.pdf` for PDF alone or `-o article.docx` for an editable Word document. Use Markdown image syntax for Word. Paths in Markdown are relative to the source document. Check `data.referenced_images` against `data.embedded_images.pdf` because raw HTML images can disappear from PDF. The agent install includes what export needs. PDF uses XeLaTeX when it is installed and otherwise prints the HTML with a browser. WebP images in a XeLaTeX PDF need Pillow. To write a report, see `edsl:edsl-reports`.

## Attach a tree to a question

Use a dedicated folder with just the files the reviewer may see. A remote job includes the entire selected snapshot, including hidden and unlinked files. Each question that renders `{{ scenario.file_tree }}` gets the tree’s text by relative path and its binary files as ordered attachments. Choose a vision model for figures.

```bash
ep file-trees create packet -o paper.ep -m "Manuscript and figures"
ep surveys create --question-type free_text --question-name review --question-text 'Check the methods and figures in {{ scenario.file_tree }}' -o survey.ep
ep jobs build --survey survey.ep --file-tree paper.ep -o review.ep
ep jobs preview-prompt review.ep review --expect-files 1
```

The preview assumes one binary figure. Check the rendered text and attachment hashes before a live run. For a single question you can also use `ep run --question 'Review {{ scenario.file_tree }}' --file-tree paper.ep --model MODEL_ID --results_description "Manuscript review" -o results.ep`. The flag supplies one scenario and replaces any existing scenario list. Use either `--file-tree` or `--scenarios`.

In Python you can choose the scenario field name.

```python
from edsl import FileTree, QuestionFreeText, Scenario

review = QuestionFreeText(question_name="review", question_text="Review {{ files }}")
review.by(Scenario({"files": FileTree.load("post.ep")})).save("review.ep")
```

Only questions that render the tree reference receive its text and attachments. Check relative paths in `data.user_prompt` and file order in `data.attachments` with `ep jobs preview-prompt review.ep review --expect-files N`. [Worked vision example](https://github.com/expectedparrot/edsl/tree/917cbeafe800de427e4b0ee9755d5f524b4e32c5/examples/filetree-vision).

For an agent skill, capture the directory containing `SKILL.md`. `ep inspect` reports its name and description in `data.skill` or flags `INVALID_SKILL_METADATA`.
