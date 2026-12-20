# Layout, Humanize schema and test copies

## Make a printable feedback card

This local example starts from scratch. If a survey already exists, use its saved names from `ep surveys questions survey.ep` and keep its wording. Install the matching `edsl[paper]` extra for PDF support.

```bash
ep surveys create --question-type linear_scale --question-name rating --question-text "How clear was the talk?" --option-json 1 --option-json 2 --option-json 3 --option-json 4 --option-json 5 --option-label "1=Unclear" --option-label "5=Very clear" --output talk.ep
ep surveys add-question talk.ep --question-type free_text --question-name comments --question-text "What could the speaker improve?"
ep humanize schema create --survey talk.ep --page-size 4x6 --collection-mode self_upload --optional comments --writing-lines comments=3 --card-label "A note to the speaker" --card-accent '#006D70' --card-font serif -o card.json
ep humanize schema validate --survey talk.ep --schema card.json
ep surveys export-pdf talk.ep --schema card.json --title "Post-talk feedback" -o card.pdf
ep surveys print-sheets card.pdf --stock letter --copies 4 -o proof-sheets.pdf
```

This produces a one-card proof and two Letter sheets of two cards each. Both PDFs have inactive QR codes. Show the proof and report the size, number of pages and collection method. Inspect another proof after a change. Preserve settings with `--base-schema card.json` and write the revision to a new file.

## Choose the layout

Start with the [question decision table](questions.md) when choosing a response format. For example, a math explanation on graph paper uses `free_text`. A curve that must be analyzed as coordinates uses `drawing`.

- Use `letter` or `a4` for a full questionnaire or exam. Use `4x6`, `5x7`, `half-letter` or `a5` for one-sided cards. Short consecutive scales with matching options and labels can share a header. If content overflows, try a sheet before editing the researcher's questions.
- Put print settings under `survey.paper`. `print_defaults` has what can be changed for each print run: `packets`, `page_size`, `collection_mode`, `collection_instructions` and `transcribe_handwriting`. `style` has how the sheets look: `name_label` and `card`. CLI flag names map to snake case, such as `--page-size` to `print_defaults.page_size`. Set `--packets` to the usual group size, such as a class of 30. Use `--writing-lines comments=3` for `questions.comments.paper.writing_lines` (1–20). Cards default to two lines.
- Card controls include `--card-label`, `--card-note`, `--card-accent '#8E3346'`, and `--card-font serif|sans`. For a logo, upload the image with `ep humanize assets upload mark.png` and pass `--card-logo-asset <asset-uuid>`. In a schema these are under `survey.paper.style.card`: `label`, `note`, `accent`, `font` and `logo` (`{"type": "asset", "asset_uuid": ...}`). Local printing fetches the logo from the asset library. Pass `--card-logo mark.png` to `export-pdf` to print a proof offline. Check legibility and contrast. Only promise anonymity when the questions and collection process support it.
- Inspect printed instructions on each skip path. Simple jumps and stop rules have best-effort directions. Read warnings about complex rules and resolve ambiguous instructions before fielding.

### Choose writing space and scales

For a math question named `work`, keep the answer as free text and print square grid paper. The number of writing lines sets the height of the space. Use `lines` to switch back to ruled paper.

```bash
ep humanize schema create --survey survey.ep --paper-layout work=grid --writing-lines work=6 -o settings.json
ep surveys export-pdf survey.ep --schema settings.json -o proof.pdf
```

The Python and HTTP interfaces use the same Humanize schema. Include only names from your survey.

```json
{
  "questions": {
    "work": {"paper": {"layout": "grid", "writing_lines": 6}},
    "contact": {"paper": {"layout": "phone"}},
    "score": {"format": {"type": "slider", "min": 0, "max": 100, "step": 5}},
    "interval": {"paper": {"min": 0, "max": 10, "step": 1}},
    "priorities": {"paper": {"layout": "boxes"}},
    "forecast": {"paper": {"layout": "histogram"}}
  }
}
```

- Free text supports `grid`, `lines`, `boxes` for one character per box, and `phone` for an international number with a leading plus. Phone numbers remain text. Reviewers transcribe math and handwriting from the scan.
- Email, URL, date and budget default to boxes. Choose `lines` for long amounts or addresses. Email and URL use two rows by default. Increase `writing_lines` for more characters. Review punctuation and replace any `[unclear]` markers in requested AI drafts.
- Numerical sliders print a line by default. Draw one X with its center at the answer. Coopr uses the nearest allowed step, starting at the minimum. The last tick is the largest selectable value. Multiple marks and crossings near a rounding boundary go to review. For very fine steps, choose `--paper-layout score=lines` to write the exact value. Use `--paper-layout score=bubbles` for up to 120 selectable circles when space permits. A digit grid takes precedence.
- To collect a range with one mark, use `--paper-layout window=bracket` on a bounded `QuestionNumericalRange`. Draw a bracket above the scale with each leg touching an endpoint. A single X means equal endpoints. The two review fields are minimum and maximum. The answer remains `{"min": 9.5, "max": 12.5}`. For half-hour steps on a 24-hour clock, set `questions.window.paper` to `{"layout":"bracket","min":8,"max":20,"step":0.5}`. Both bounds must be provided by the question or paper settings. Use a single-day window in increasing order.
- A numerical range with a slider under `paper` prints separate minimum and maximum lines. Add `"layout": "bubbles"` within that object for two bubble scales. Linear scales and five-point Likert questions retain bubbles by default. Choose `--paper-layout rating=x` to use the nearest labeled rating instead.
- Rank uses bubbles by default. With `boxes`, write the rank beside each selected item. Each rank must appear once.
- Distribution uses written percentages by default. The optional histogram uses one bubble per column in 10 percentage point steps. Include zeros. The total must be 100%. The filler and Results use fractions totaling 1.
- A side-by-side table mixes choice groups with text and number cells. Wide tables may need a larger page or online collection.
- Use a drawing question for coordinates. Each named curve gets its own plot. Locked reference lines require online collection. Coopr estimates simple paths locally and sends drawings for review. Compare the trace with the scan and redraw ambiguous paths, especially crossings and loops. Stroke order is an estimate.

## Collection mode

Use one QR per page. Set `survey.paper.print_defaults.collection_mode` with `--collection-mode` on schema creation, local PDF export or registration. The settings below describe what to print and whether participants can send photos. Organizers can scan in every mode.

| Request | Mode | Paper-only instructions |
| --- | --- | --- |
| “We collect them at the door” | `proctor` (default) | Return the form to the organizer. The smaller QR is for the scanner. |
| “Let each student send a photo” | `self_upload` | Scan to upload a photo with all four corners visible. |
| “Students can upload or hand it in” | `either` | Upload or return the form. Choose one route. |

To specify a drop box, use `--collection-mode proctor --collection-instructions "Leave your card in the box by the exit."`. This overrides the instruction text on cards and sheets. Keep it within 100 characters and check fit. The heading, QR behavior and online continuation directions still follow the mode. Check existing custom text whenever switching modes.

Use numbered packets when duplicate submission is possible. The same QR can also open the online section even when phone uploads are disabled.

## Continue online

The paper portion is a contiguous prefix. Use fixed prompts, options and rows. See the [supported types and layouts](questions.md) for choices, tables, drawings, writing and structured answers. Use a matching Coopr scanner for extended fields. Keep dropdowns at 20 options or fewer, grids at 12 columns or fewer, and lists and distributions at 20 entries or fewer. Check that each question fits a page.

For a numerical question, set `questions.NAME.paper.digits` to 1–12 for an unsigned integer bubble grid. Include leading zeros. Otherwise use the configured slider or write the number. For an edit, use proofreading marks directly on the printed original. A reviewer enters the complete final revision. Use `--writing-lines NAME=5` for more space below the passage. Enter printed probabilities as percentages, but supply fractions totaling 1 to the PDF filler. Use each printed field name from the review receipt when resolving a scan.

The first unsupported question or explicit `online` starts the browser section, including all later questions. `paper` requires print support at that position and `auto` restores the default. If the first question requires the browser, use a web survey. A local write-in fallback cannot enable scan collection for that instrument.

For a survey with a printed `rating` and an interview called `followup`, configure a question-by-question presentation. Save the settings with the deployed survey. For example, the following fragment prints 20 numbered packets unless a run asks for another number.

```json
{
  "survey": {
    "paper": {
      "modes": {"rating": "paper", "followup": "online"},
      "allow_online_first": false,
      "print_defaults": {"packets": 20, "page_size": "a4", "collection_mode": "self_upload"}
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
