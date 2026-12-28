## Humanize schema — styling and question configuration

For printed responses, use `ep skills show edsl-human-survey-paper --reference references/questions.md` to choose a question type and its paper layout. Use [the paper quick start](paper-surveys.md) for registration and review.

## Contents

- [Making questions optional](#making-questions-optional)
- [Format options by question type](#format-options-by-question-type)
- [Review an earlier answer](#review-an-earlier-answer)
- [Matrix preselection](#matrix-preselection)
- [Survey progress](#survey-progress)
- [Requiring Expected Parrot login](#requiring-expected-parrot-login)
- [Survey logo](#survey-logo)
- [Question time limits](#question-time-limits)
- [Attention checks (custom validation)](#attention-checks-custom-validation)
- [Exclusive options (checkbox)](#exclusive-options-checkbox)
- [Distribution questions](#distribution-questions)
- [Submitting indicator](#submitting-indicator)
- [Human verification](#human-verification)
- [Full schema support matrix](#full-schema-support-matrix)
- [Reading a deployed schema](#reading-a-deployed-schema)
- [Initial checkbox selections](#initial-checkbox-selections)
- [Checkbox Select all](#checkbox-select-all)
- [Updating the schema on a live survey](#updating-the-schema-on-a-live-survey)

The `humanize_schema` parameter controls how questions render in the web UI. It is a dict with two optional top-level keys:

```python
humanize_schema = {
    "questions": {
        "question_name": { ... },  # per-question config
    },
    "survey": {
        "custom_css": "...",       # survey-wide CSS
        "login_required": True,    # require an Expected Parrot account
        "progress": {"type": "bar"},
        "branding": {"logo": {...}},
    }
}
```

### Edit an existing local schema

Start with the approved settings in `--base-schema`, apply the controls you want to change, and save the validated result with `--output`. For example, allow participants to revise earlier answers until they reach the question named `reveal`:

```bash
ep humanize schema create --survey survey.ep --base-schema web.json --back-button --no-back-past reveal --output revised.json
```

Participants can return to the reveal question from a later screen. Once they reach it, they cannot go back across it to the earlier questions. The command operates locally.

### Requiring Expected Parrot login

Set `survey.login_required` to `True` to require browser respondents to sign in
to an Expected Parrot account. Logged-out visitors are sent to sign in and
returned to the survey afterward. The same option is available in the survey's
owner settings under **Survey settings → Account required**.

```python
schema = {"survey": {"login_required": True}}
info = survey.humanize(human_survey_name="Study", humanize_schema=schema)
```

For a deployed survey, save the partial schema as `schema-patch.json` and patch it
without creating a new survey link:

```json
{"survey": {"login_required": true}}
```

```bash
ep humanize schema patch <human-survey-uuid> --schema schema-patch.json
```

When enabled, completed responses include the respondent's account username as
the `agent.expectedparrot_username` result trait. This identifies respondents
by their Expected Parrot username; explain its collection and use to
participants.

Prolific participants must sign in too. A survey that requires sign-in can't be
taken by an AI agent through its agent link, even with agent access on. Its
preview links also need sign-in: any signed-in Expected Parrot account can open
them.

### Making questions optional

By default all questions are required. Set `optional: True` to let respondents skip:

```python
schema = {
    "questions": {
        "feedback": {"optional": True},
    }
}
info = survey.humanize(human_survey_name="Study", humanize_schema=schema)
```

To ask respondents before they leave an optional question unanswered, also set
`request_response: True`. They can go back to it or continue without answering:

```python
"feedback": {"optional": True, "request_response": True},
```

It requires `optional: True` and has no effect for `interview` and `rank`. A partly
completed answer, such as a matrix with rows left blank, counts as unanswered.

### Format options by question type

Some question types support a `format` field to change the UI widget:

| Question type | Format options | Default |
|---|---|---|
| `multiple_choice` | `"radio"`, `"dropdown"` | `"radio"` |
| `likert_five` | `"radio"`, `"dropdown"` | `"radio"` |
| `linear_scale` | `"radio"`, `"dropdown"`, `"stars"` | `"radio"` |
| `yes_no` | `"radio"`, `"dropdown"` | `"radio"` |
| `numerical` | `"input"`, `"slider"`, `"thermometer"`, `"gauge"` | `"input"` |
| `numerical_range` | `"input"` | `"input"` |

```python
schema = {
    "questions": {
        "rating": {
            "format": {"type": "slider", "min": 0, "max": 100, "step": 5}
        },
        "category": {
            "format": {"type": "dropdown"}
        },
    }
}
```

Slider, thermometer and gauge formats (numerical only) support `min`, `max`, and `step` (all floats, validated: min < max, step > 0).

Use `{"type": "stars"}` for a star rating on a `linear_scale`. Its options must
count up from 0 or 1 to at most 10, such as `[1, 2, 3, 4, 5]`, and be written out
in the question rather than piped. `option_labels` appear under their stars. The
question can't be in `randomize_scale_direction()`.

For a matrix, `format` controls whether respondents see the full grid, one row
at a time, cards to sort, or scales between two opposites:

```python
schema = {
    "questions": {
        "ratings": {
            "format": {"type": "carousel", "advance_on_select": True}
        }
    }
}
```

Use `{"type": "table"}` for the whole grid (default). Use carousel for long
column labels or phone-heavy samples. `advance_on_select` defaults to `True`;
set it to `False` when respondents are likely to review and revise answers.

Use `{"type": "drag_and_drop"}` for sorting tasks: each row is a card that
respondents move into a box for its column. Add `"one_by_one": True` for long
lists, to show only the next card to place. Answers have the same form as the
table's. It shows `item_labels` and `column_labels`, but a matrix with
`cell_labels` is refused.

Use `{"type": "bipolar"}` when each row runs between its own two opposites, such
as slow to fast. Give the ends as `cell_labels` for the first and last column:
`{"speed": {"1": "Slow", "5": "Fast"}}`. Every row needs both ends and no text in
between, and the question can't be in `questions_to_randomize`. Row keys are not
shown, so add `item_labels` if rows need headings.

### Check numerical slider answers

Run `ep humanize schema validate --survey survey.ep --schema web.json` and read the JSON `warnings`. A slider can be configured correctly yet offer values outside the saved numerical question’s answer bounds. Each warning names the question and a selectable value to check. For example, a slider from 0 to 52 by fives offers 50, which a question capped at 45 rejects. A narrower slider can be intentional. The check covers thermometers and gauges too. It uses fixed answer bounds and also runs during local schema creation.

### Review an earlier answer

Suppose someone choosing East should see their answer again and be able to change it. Give the review its own question name and the same choices.

```sh
ep surveys create --question-type multiple_choice --question-name route --question-text 'Which route?' --option East --option West --output routes.ep
ep surveys add-question routes.ep --question-type multiple_choice --question-name review --question-text 'Review the route' --option East --option West
ep surveys add-skip-rule routes.ep --question review --expression "{{ route.answer }} != 'East'"
```

Save this as `review.json`.

```json
{"questions":{"review":{"preselect_from":["route"]}}}
```

```sh
ep humanize schema validate --survey routes.ep --schema review.json --answers '{"route":"East"}'
```

Expect `data.review_answers.review` to equal `East`. This checks the initial selection. Use `ep surveys check-paths` separately to check that West skips review. Submit a changed answer and verify that the first answer is still available. For several retries, list the earlier questions newest first. A skipped attempt supplies no answer. A preselected option can be submitted unchanged.

### Matrix preselection

Preselection fills a matrix column before the respondent arrives:

```python
schema = {
    "questions": {
        "ratings": {
            "preselection": {
                "rules": [{
                    "match": {"type": "all"},
                    "option": {"type": "text", "value": "Neutral"},
                }]
            }
        }
    }
}
```

The preselected option text must exactly match one of `question_options`. A preselected value is present before the respondent interacts with the question.

### Survey progress

Surveys show a percent-labelled bar by default. Configure it under `survey`:

```python
{"survey": {"progress": {"type": "bar", "label": {"type": "percent"}}}}
```

Use `{"type": "hidden"}` for no indicator. Use `{"type": "steps",
"marker": "number", "steps": [...]}` for named or numbered sections; every
non-final step needs a `complete_after` question/instruction name, while the
final step may omit it. Ask whether the researcher wants the default bar,
hidden progress, or meaningful steps when survey length or section structure
makes progress feedback consequential.

### Survey logo

`survey.branding.logo` draws a logo in a banner above the questions. A schema
never carries image bytes: upload the image to the asset library first and
reference its uuid.

```bash
ep humanize schema set <human-survey-uuid> --logo-file lab_logo.png --logo-alt "Acme Research logo" --logo-position center
```

`alt` is required (up to 200 characters); use `""` to mark the logo decorative.
`position` is `"left"` (default), `"center"`, or `"right"`. There is no size
field; resize with `.edsl-logo` in `custom_css` (see **edsl:edsl-human-survey-css**).
Uploads accept PNG, JPEG, WebP, and static GIF up to 2 MB and 4096 px per side.
Re-uploading an identical file returns the existing asset.

From the CLI:

```bash
ep humanize assets upload lab_logo.png
ep humanize assets list
ep humanize schema set <uuid> --logo-asset <asset_uuid> --logo-alt "Acme Research logo"
ep humanize schema set <uuid> --logo-file lab_logo.png --logo-alt "Acme Research logo"
ep humanize schema set <uuid> --clear-logo
```

`--logo-file` uploads and applies in one step and works only on `schema set`;
`schema create` makes no server calls, so it takes `--logo-asset`. A new logo
needs `--logo-alt` or `--logo-decorative`. `--logo-alt`, `--logo-decorative`, or
`--logo-position` alone patches that field of the existing logo.

When a schema names another author's asset, it is copied into your library and
the uuid rewritten; the create response reports the mapping in
`asset_substitutions`.

### Question time limits

`time_limit` shows a countdown above the question. At zero the answer locks and
the respondent clicks **Next**; whatever they entered is submitted, and an
unanswered question is recorded as unanswered even if it is not optional.

```python
schema = {
    "questions": {
        "feedback": {"time_limit": {"duration": {"type": "fixed", "seconds": 300}}},
    }
}
```

`seconds` must be 30–7200, and `"type": "fixed"` is required. Time limits are
ignored under `survey.presentation: "group"`, even for a question alone in its
group. The countdown runs in the browser, so a reload restarts it. A time limit
changes what is measured; confirm it with the researcher and record it in the
plan.

### Attention checks (custom validation)

Multiple choice questions support `custom_validation` to require a specific answer — useful for attention checks:

```python
schema = {
    "questions": {
        "attention_check": {
            "custom_validation": {"select_exact_answer": "Blue"}
        }
    }
}
```

### Exclusive options (checkbox)

`checkbox` and `checkbox_with_other` support `exclusive_options` — options that stand alone. Checking one clears every other selection; selecting anything else clears it.

```python
schema = {
    "questions": {
        "channels": {
            "exclusive_options": ["None of the above"],
        }
    }
}
```

Each entry must match an option in the question's `question_options` **exactly**, byte for byte — this marks a "None of the above" you already wrote rather than injecting a new label, so the submitted answer stays an ordinary member of the option list. Entries are not whitespace-stripped, and duplicates are rejected. More than one option can be exclusive; checking either clears the other. On `checkbox_with_other`, an exclusive option also clears the respondent's write-in entries.

Omit the key for the default: no option is exclusive.

### Distribution questions

Respondents answer a `QuestionDistribution` by painting probability across its
outcomes or bins; the percentages always total 100%. Two settings apply:

```python
schema = {
    "questions": {
        "commute_minutes": {
            "initial_distribution": {"type": "empty"},
            "distribution_summary": {"statistics": [{"type": "mean"}]},
        }
    }
}
```

`initial_distribution` is `{"type": "uniform"}` (default) or `{"type": "empty"}`.
Uniform gives every bin equal probability regardless of width, and a respondent
can submit it untouched, so an untouched answer is indistinguishable from an
endorsed uniform belief. Empty requires painting before **Next**. This anchors
responses like matrix preselection: confirm the choice with the researcher.

`distribution_summary` shows implied statistics beneath the chart, updated as
the respondent paints; omit it for none. `statistics` lists `{"type": "mean"}`
and/or `{"type": "variance"}` in display order (default: both). They assume
probability is spread evenly within each bin, appear only for finite numeric
bins, and do not change the submitted answer.

Distribution questions accept no other per-question keys: they cannot be
`optional` and take no `time_limit` or `submitting_indicator`.

### Submitting indicator

**Only set this when a background question runs immediately after the question** — a thinking question or a `QuestionImageGeneration`. That inference is the wait it covers; on an ordinary question the next screen appears at once, and the callout flashes up for no reason.

When a respondent clicks **Next** and a background question runs in between, `submitting_indicator` shows a callout box during that wait instead of leaving the respondent on an unresponsive screen. Match the title to what is actually happening — "Analyzing your answer…" for a classification step, "Creating your image…" for a generation, which is a wait long enough that an unlabeled screen reads as broken:

```python
schema = {
    "questions": {
        "issue_description": {
            "submitting_indicator": {"type": "callout", "title": "Analyzing your answer…"},
        }
    }
}
```

Set it on the question the respondent submits, not the background question that runs afterward. `type` must be `"callout"`. `title` is optional (1–200 characters); omit it to get the default, "Processing your response...". The callout always carries the subtitle "We'll continue automatically when it's ready."

See the support matrix below for exceptions.

### Human verification

To check that respondents are human, set `human_verification` on a named `SurveyMessage`. It shows a Cloudflare Turnstile check, which respondents must pass to continue past that page:

```python
schema = {"questions": {"verify": {"human_verification": "turnstile"}}}
```

Only `survey_message` accepts it. In a survey paged by group, the check covers the page that contains the message. AI agents can't complete a survey that uses it, so don't combine it with an agent link. Running the survey with a model skips the check, and `ep humanize serve-local` doesn't show it.

### Full schema support matrix

| Question type | `optional` | `format` | `custom_validation` |
|---|---|---|---|
| `free_text` | yes | — | — |
| `budget` | yes | — | — |
| `checkbox` | yes | — | — |
| `checkbox_matrix` | yes | — | — |
| `checkbox_with_other` | yes | — | — |
| `date` | yes | — | — |
| `date_time` | yes | — | — |
| `demand` | no | — | — |
| `dict` | no | — | — |
| `distribution` | no | — | — |
| `drawing` | yes | — | — |
| `dropdown` | yes | searchable option picker | — |
| `edit` | yes | — | — |
| `email` | yes | — | — |
| `file_upload` | yes | — | — |
| `interview` | yes | — | — |
| `likert_five` | yes | radio/dropdown | — |
| `linear_scale` | yes | radio/dropdown/stars | — |
| `list` | yes | — | — |
| `matrix` | yes | table/carousel/drag_and_drop/bipolar | — |
| `multiple_choice` | yes | radio/dropdown | `select_exact_answer` |
| `multiple_choice_with_other` | yes | — | — |
| `numerical` | yes | input/slider/thermometer/gauge | — |
| `numerical_range` | yes | input | — |
| `rank` | yes | — | — |
| `side_by_side` | no (set `required` on its columns) | — | — |
| `top_k` | yes | — | — |
| `url` | yes | — | — |
| `yes_no` | yes | radio/dropdown | — |

`time_limit` is accepted by every type in the table except `interview`, `distribution` and `drawing`.

`drawing` shows the plot with its axes, labels and any locked reference lines. Respondents drag to sketch or tap to add connected points, and can type a point's coordinates. With named lines, a button for each line chooses which one to draw and shows whether it's done, required or optional. **Undo**, **Redo** and clear buttons sit below the plot. An optional drawing can be left empty, which leaves the question unanswered. `drawing` also supports `drawing_size` (`"small"`, `"medium"` or `"large"`, the default), which caps the plot's width, and `show_background_text` (default `false`), which shows "Draw here" on an empty plot that has no `initial_lines`.

`file_upload` also supports `max_files` (1–10, default 10), `max_file_size_bytes` (up to 1 GB, the default) and `blocked_extensions` (lowercase, without the dot, e.g. `["exe", "zip"]`). Only the filename is checked against `blocked_extensions`, not the file's contents.

`dropdown` uses the question's large option set. Respondents enter search terms in a combo box, choose from up to `top_k` ranked matches (5 by default), and the chosen option fills the input. The stored EDSL answer remains a one-item list holding the option's text. Respondents must choose a listed option.

`compute`, `detect_ai`, `image_generation` and `random` run automatically. They accept neither `javascript` nor `submitting_indicator`. Approved accounts can add JavaScript to respondent-facing questions, including survey messages. See `edsl:edsl-human-survey-javascript`.

`interview`, `distribution` and `survey_message` also exclude `submitting_indicator`.

`interview` also supports `interview_mode`: text (default), voice, or both. It also supports `intro_screen` (custom text shown before the interview starts, both modes), `voice_interview_config` (spoken language and `voice_option` for how the AI interviewer sounds in voice mode), and `text_interview_config` (language, interviewer name, end message, checklist, end policy, composer locking). A text interviewer can also show images inline from an attached scenario. See [interview questions](question-interview.md).

### Reading a deployed schema

```bash
ep humanize schema get <uuid> --out schema.json
```

Without `--out`, the JSON envelope contains `data.humanize_schema`. Python users
can call `Coop().get_human_survey_humanize_schema(uuid)`; it returns the stored
schema or `None` if none was set. `.json.gz` output is compressed; other suffixes
produce plain JSON. Inspect current settings before constructing a narrow patch,
especially when replacing lists such as checklist items.

### Initial checkbox selections

Use `preselected_options` on a checkbox to start with exact option labels
checked. Omit it to start empty. Each label must match one option, the list
must fit the selection limit and an exclusive option must appear alone.
Only labels in the served sample start checked. A saved answer takes
precedence, including an empty list when the respondent cleared every box.

For an image puzzle, make each named polygon a checkbox option. Supply the
image in the last prompt block, set `hot_spot.regions` by option label and
set `select_all` to null. For example, use `"preselected_options": ["West"]`
to highlight the West polygon. Check the initial state in preview and
resume after deselecting it.

### Rating regions on an image

For a survey that asks which parts of a picture someone likes or dislikes,
use a matrix with one row per region. The following example allows one
marked region. Supply a 600 by 300 pixel image with the two products side by side.

```python
from edsl import FileStore, QuestionMatrix, ScenarioList, Survey

products = QuestionMatrix(
    question_name="products",
    question_text="Rate one product.\n\n![]({{ scenario.picture }})",
    question_items=["Left", "Right"],
    question_options=["Dislike", "Neutral", "Like"],
    neutral_option="Neutral", min_non_neutral=1, max_non_neutral=1,
)
survey = Survey([products])
pictures = ScenarioList.from_list("picture", [FileStore("products.png")])
schema = {"questions": {"products": {"hot_spot": {
    "width": 600, "height": 300, "show_outlines": True,
    "regions": {
        "Left": [[0, 0], [300, 0], [300, 300], [0, 300]],
        "Right": [[300, 0], [600, 0], [600, 300], [300, 300]],
    },
}}}}
```

Pass the survey, scenarios and schema together to Humanize. Coopr cycles
from Neutral to Like to Dislike and back to Neutral on each click, tap or
keyboard activation. A valid answer could be
`{"Left": "Dislike", "Right": "Neutral"}`. The row limits also apply to
model answers. For a model, describe the regions in the prompt or use
self-explanatory row names. Humanize draws the polygons in the browser.

For simple on/off regions, use a checkbox with the polygon names as
options. For a location anywhere on the picture, use `QuestionImageClick`.

### Checkbox Select all

Set `{"questions": {"features": {"select_all": None}}}` in Python (JSON `null`)
to remove the ordinary checkbox Select all control. Omitting the field preserves
the default. It does not apply to `checkbox_with_other`, which has no such control.
Exclusive options are excluded from Select all. The only accepted label is
`"Select all"`; this is not a way to customize its wording.

### Updating the schema on a live survey

To change the humanize schema after a survey is already deployed — without re-running `.humanize()` and minting a new survey — patch it on Coop. This is the practical way to tweak `QuestionInterview` settings (checklist, end policy, interviewer name, mode) on a live interview.

```json
{"questions": {"my_interview": {"text_interview_config": {"interviewer_name": "Dr. Lopez"}}}}
```

```bash
ep humanize schema patch <human-survey-uuid> --schema schema-patch.json
```

The `partial_schema` is **deep-merged** into the stored schema: nested dicts merge key-by-key, so the call above changes only `interviewer_name` and leaves the rest of `text_interview_config` untouched. But lists, scalars, and explicit `None` **replace** the existing value wholesale — sending a `checklist` `items` list replaces the whole array rather than appending. The merged result is re-validated as a whole, so unknown keys or invalid values are rejected (`HumanizeSchemaValidationError`). Returns `{"humanize_schema": <updated schema>}`.
