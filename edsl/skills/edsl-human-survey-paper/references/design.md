# Layout, Humanize schema and test copies

## Make a printable feedback card

This local example starts from scratch. If a survey already exists, use its saved names from `ep surveys questions survey.ep` and keep its wording. Install the matching `edsl[paper]` extra for PDF support.

```bash
ep surveys create --question-type linear_scale --question-name rating --question-text "How clear was the talk?" --option-json 1 --option-json 2 --option-json 3 --option-json 4 --option-json 5 --option-label "1=Unclear" --option-label "5=Very clear" --output talk.ep
ep surveys add-question talk.ep --question-type free_text --question-name comments --question-text "What could the speaker improve?"
ep humanize schema create --survey talk.ep --paper --page-size 4x6 --collection-mode self_upload --optional comments --writing-lines comments=3 --card-label "A note to the speaker" --card-accent '#006D70' --card-font serif -o card.json
ep humanize schema validate --survey talk.ep --schema card.json
ep surveys export-pdf talk.ep --schema card.json --title "Post-talk feedback" -o card.pdf
ep surveys print-sheets card.pdf --stock letter --copies 4 -o proof-sheets.pdf
```

This produces a one-card proof and two Letter sheets of two cards each. Both PDFs have inactive QR codes. Show the proof and report the size, number of pages and collection method. Inspect another proof after a change. Preserve settings with `--base-schema card.json` and write the revision to a new file.

## Choose the layout

- Use `letter` or `a4` for a full questionnaire or exam. Use `4x6`, `5x7`, `half-letter` or `a5` for one-sided cards. Short consecutive scales with matching options and labels can share a header. If content overflows, try a sheet before editing the researcher's questions.
- Put print settings under `survey.paper`. CLI flag names map to snake case, such as `--page-size` to `page_size`. Use `--paper` for `enabled`. Use `--writing-lines comments=3` for `questions.comments.paper.writing_lines` (1–20). Cards default to two lines.
- Card controls include `--card-label`, `--card-note`, `--card-accent '#8E3346'`, `--card-font serif|sans` and `--card-instructions` (paper-only submissions, up to 100 characters). `--card-logo mark.png` embeds `card_logo_png` as base64. The PNG limit is 96 KiB, 1,600 pixels per side and 1.2 megapixels. Check legibility and contrast. Only promise anonymity when the questions and collection process support it.
- Inspect printed instructions on each skip path. Simple jumps and stop rules have best-effort directions. Read warnings about complex rules and resolve ambiguous instructions before fielding.

## Collection mode

Use one QR per page. Set `survey.paper.collection_mode` with `--collection-mode` on schema creation, local PDF export or registration. The settings below describe what to print and whether participants can send photos. Organizers can scan in every mode.

| Request | Mode | Paper-only instructions |
| --- | --- | --- |
| “We collect them at the door” | `proctor` (default) | Return the form to the organizer. The smaller QR is for the scanner. |
| “Let each student send a photo” | `self_upload` | Scan to upload a photo with all four corners visible. |
| “Students can upload or hand it in” | `either` | Upload or return the form. Choose one route. |

To specify a drop box, use `--collection-mode proctor --collection-instructions "Leave your card in the box by the exit."`. This overrides the instruction text on cards and sheets. Keep it within 100 characters and check fit. The heading, QR behavior and online continuation directions still follow the mode. Legacy `card_instructions` is a fallback for paper-only cards. Check existing custom text whenever switching modes.

The legacy `phone_upload` boolean still works. True maps to `self_upload` and false maps to `proctor`. Avoid supplying both settings. Use numbered packets when duplicate submission is possible. The same QR can also open the online section even when phone uploads are disabled.

## Continue online

The paper portion is a contiguous prefix. Use fixed prompts, options and rows. Paper supports single and multiple choice, rating scales, short dropdowns, top K, ranks, matrices (including checkbox and text rows), Other choices, messages, text, Markdown, edits, numbers and ranges, dates and times, email, URLs, lists, budgets, distributions, demand and flat dict, extract or Pydantic records. Use a matching Coopr scanner for extended fields. Keep dropdowns at 20 options or fewer, grids at 12 columns or fewer, and lists and distributions at 20 entries or fewer. Check that each question fits a page.

For a numerical question, set `questions.NAME.paper.digits` to 1–12 for an unsigned integer bubble grid. Include leading zeros. Otherwise write the number. For an edit, use proofreading marks directly on the printed original. A reviewer enters the complete final revision. Use `--writing-lines NAME=5` for more space below the passage. Enter printed probabilities as percentages, but supply fractions totaling 1 to the PDF filler. Use each printed field name from the review receipt when resolving a scan.

The first unsupported question or explicit `online` starts the browser section, including all later questions. `paper` requires print support at that position and `auto` restores the default. If the first question requires the browser, use a web survey. A local write-in fallback cannot enable scan collection for that instrument.

For a survey with a printed `rating` and an interview called `followup`, configure a question-by-question presentation. Save the settings with the deployed survey. For example, the following fragment requests 20 distinct packets.

```json
{
  "survey": {
    "paper": {
      "enabled": true, "page_size": "a4", "collection_mode": "self_upload",
      "packets": 20, "modes": {"rating": "paper", "followup": "online"},
      "allow_online_first": false
    }
  }
}
```

Use `--paper-mode followup=online --wait-for-paper` with schema create. The participant uploads each sheet or lets staff scan it, then resumes through the private QR after review. Pipe `{{ rating.answer }}` into an AI interview guide. A blank trailing section can resume online. A stop rule may finish entirely on paper.

For independent sections, `--allow-online-first` lets someone answer online before staff scan the paper. This excludes interviews, non-default routing and piped wording. Give the participant time to save their private link before returning the sheet. Check `data.online` on the proof and registration receipts.

## Fill out an exam or simulate scans

Use a separate fillable proof for a PDF viewer. To generate marked test copies, supply a JSON object keyed by printed question names or an array in packet order. This example continues the card above.

```bash
ep surveys export-pdf talk.ep --schema card.json --title "Post-talk feedback" --fillable -o fillable.pdf
printf '%s\n' '[{"rating":4,"comments":"More examples"},{"rating":[2,3]}]' > answers.json
ep surveys fill-pdf card.pdf --answers answers.json -o marked.pdf
```

Keep option types exact. Use arrays for checkbox selections or deliberate double marks. Missing or null values leave blanks. Write-ins are typeset. Fill the original EDSL PDF with its embedded layout before arranging cards on print sheets. A marked PDF retains any live codes. Only upload synthetic responses to a dedicated test survey using that test survey's registered form.

For physical testing, print single-sided at 100%, measure the first card, cut along the guides and photograph one card at a time. Retain all four corner marks and the QR.
