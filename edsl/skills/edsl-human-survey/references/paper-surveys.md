# Print a survey or exam and collect scans

Use the `paper` extra for local proofs and test copies. Check the survey question names first. A proof has no live upload code.

```bash
ep humanize schema create --survey survey.ep --paper --phone-upload --packets 20 --page-size a4 --writing-lines feedback=5 --paper-mode followup=online -o settings.json
ep surveys export-pdf survey.ep --schema settings.json --fillable --title "Session feedback" -o proof.pdf
ep surveys fill-pdf proof.pdf --answers answers.json -o marked.pdf
```

The JSON settings for that example are

```json
{
  "survey": {
    "paper": {
      "enabled": true, "phone_upload": true, "packets": 20, "page_size": "a4",
      "modes": {"followup": "online"}, "allow_online_first": false
    }
  },
  "questions": {"feedback": {"paper": {"writing_lines": 5}}}
}
```

Use `auto` for default behavior, `paper` to require print support, or `online` to start the online section. Put printable questions first. The first online or unsupported question and everything after it run in Humanize. The paper section supports static multiple choice, yes/no, Likert, linear scales, checkboxes and free text. Give free text 1–20 lines. Use question-by-question presentation for mixed surveys. A survey with no printable prefix should use the standard browser link.

The default continuation waits for all paper sheets and review. It can pick up a blank trailing section. Pipe paper responses into interview guides with `{{ feedback.answer }}`. For independent questions use `--allow-online-first` so staff can scan the paper later. This mode excludes rules, piped wording and interviews. Use `--wait-for-paper` to restore the default.

For manual testing, open a fillable proof in a PDF viewer. For simulated scans, use a JSON object like `{"rating":4,"feedback":"More examples"}` or an array in packet order. Keep option types exact. Use arrays for checkboxes or intentional double marks. Missing or null answers leave blanks. Write-ins are typeset. The filler works on original EDSL PDFs with embedded layouts and never uploads the new file. Registered codes remain live in test copies. Only submit test scans to a dedicated test survey.

## Register and collect

Use an authorized, active, anonymous Humanize survey with the schema deployed. Check the destination and registration warnings. A schema alone creates no form. If phone upload is off the organizer scans the sheets. Handwriting transcription requires explicit opt-in and a configured server. It sends marked answer crops to OpenAI and requires review.

```bash
ep humanize paper create UUID --packets 20 -o forms.pdf
ep humanize paper list UUID
ep humanize paper upload UUID scans.pdf --form FORM_UUID --upload-id UPLOAD_UUID
ep humanize paper status UUID --form FORM_UUID
ep humanize paper review UUID --form FORM_UUID
ep humanize paper review UUID --form FORM_UUID --batch BATCH_UUID --index 0 --sheet 1 -o page.jpg
ep humanize paper resolve UUID --form FORM_UUID --batch BATCH_UUID --index 0 --answers corrected.json
ep humanize responses UUID
```

Generate a fresh upload UUID per file and preserve it for retries. Omit `--form` only when exactly one form exists. Review indexes start at zero and sheet numbers at one. Corrected JSON must contain all printed names, including nulls for skipped questions. Use `--discard --yes` only with authorization. Keep review images, answer files and QR codes private. Anyone with a packet code can resume its online portion until submission. Never photocopy a numbered packet. Give each person one set and ask them to save the link before returning their sheets.

## Feedback cards

Use `--page-size 4x6`, `5x7`, `half-letter` or `a5` for a single-sided card. Group matching short linear scales together. Each write-in has two lines by default. Set `--card-label "A note to the speaker"` and an optional `--card-note` via schema create. These set `survey.paper.card_label` and `card_note`. Include anonymity claims only when accurate. Use `--page-size` and `--phone-upload` on both `ep surveys export-pdf` and `ep humanize paper create` to override defaults. Phone-enabled cards and sheets say **Scan to submit**. Staff-only cards ask for their return. Only a registered form can accept uploads. Proof QR codes are placeholders. Print at actual size and scan one card per page.
