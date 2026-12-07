---
name: edsl-file-trees
description: Use EDSL FileTree to capture Git-backed directories and agent skills, export illustrated Markdown, or pass text and image attachments to a vision model through a Scenario.
---

# EDSL FileTree

## Capture and restore a directory

Choose a directory containing the document and every asset it refers to. Save
the package outside that directory. Repeat the create command against the same
package after edits to record the next revision.

```bash
ep file-trees create drafts/post -o post.ep -m "First draft"
ep inspect post.ep
ep log post.ep
ep file-trees materialize post.ep --ref HEAD -o preview/post
```

Materialize into a new or empty directory. Supply a commit or tag with `--ref`
to recover that revision's files, including images since replaced or removed.
Git stores readable text and SHA-256 pointers. The portable `.ep` includes the
asset bytes for offline use. On a FileTree-capable Coop server, use `ep push post.ep` to publish
the current revision and `ep clone owner/alias --path copy.ep` to fetch it. Only the
owner's clone includes history; other readers get the current revision as one commit.
If `ep push` reports that Coop has a newer version, run `ep pull` first.
To keep a text file opaque, add its tree-relative path, e.g.
`--blob runs/job.json`, on each capture.

## Export a Markdown document and its figures

```bash
ep file-trees export post.ep --source reports/post.md -o article.pdf
ep file-trees export post.ep --source reports/post.md --output-dir exports/
```

With exactly one Markdown file, omit `--source`. Use `-o article.html` or
`-o article.md` for a single file with embedded images. The directory form
writes `post.md`, `post.html`, and `post.pdf` from the same revision.
All three formats require Pandoc. PDF also requires XeLaTeX, plus Pillow for
WebP figures. Use `--font` to choose an installed PDF body font.

In `reports/post.md`, reference a figure at `images/chart.png` using the
relative path `../images/chart.png`. In the JSON receipt,
check `data.source` and `data.commit`, then compare `data.referenced_images`
with `data.embedded_images.pdf` when exporting PDF. An unused image can live in
the package without appearing in the article. A raw HTML image can appear in
the HTML export while the PDF renderer skips it. Use Markdown image syntax for
figures that belong in all three formats.

## Give a model the text and binary files

Build a job with a tree-valued scenario field and reference the field in the
question that needs the files.

```python
from edsl import FileTree, Model, QuestionFreeText, Scenario

review = QuestionFreeText(question_name="review", question_text="Review {{ files }}")
review.by(Scenario({"files": FileTree.load("post.ep")})).by(Model("gpt-4o")).save("review.ep")
```

Run `ep jobs preview-prompt review.ep review` before inference. Inspect
`data.user_prompt` for literal text and relative paths, and `data.attachments`
for the binary files in the same numbered order. Add `--expect-files N` to
verify a known count. A question without a rendered tree reference receives
none of its contents.

For a worked vision example, use the saved job in the EDSL repository's
`examples/filetree-vision` directory. The note gives the batch and selects a
card color and the PNG supplies the code. [Example files](https://github.com/expectedparrot/edsl/tree/917cbeafe800de427e4b0ee9755d5f524b4e32c5/examples/filetree-vision).

From that directory, check the input and read the recorded answer offline.

```bash
ep jobs preview-prompt job.ep receipt --expect-files 1 --expect-text purple --forbid-text 74923
ep results select --file results.ep --column answer.receipt
```

The recorded `gpt-4o-mini` answer was `KITE-724/74923`. For a fresh live
check, run `ep run job.ep --local --fresh --output rerun.ep` with OpenAI
credentials, then select `answer.receipt` from `rerun.ep`.

## Package an agent skill

Capture the folder whose root contains `SKILL.md` so relative paths to its
scripts and references survive a restore.

```bash
ep file-trees create my-skill -o my-skill.ep
ep inspect my-skill.ep
```

Look for the front matter's `name` and `description` in `data.skill`. If either
field is missing or malformed, inspect the `INVALID_SKILL_METADATA` warning.
