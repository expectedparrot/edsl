---
name: edsl-human-survey-live-results
description: Publish a shared-state survey dashboard at an EP-hosted live results URL, choose or rename its slug, and show the link after submission. Use for public status tables, average ranks, and pooled forecast charts.
---

# Live results for human surveys

A human survey deployment can publish a standalone page at `/live/<slug>`. Anyone with the URL can open it. The thank-you screen reveals the link to a browser respondent after submission. Use the owner's **Shared state** dashboard for monitoring when the study calls for an internal view.

## Prepare the shared state

Declare each public table with `dashboard_table(...)` in the machine's `view` mapping. Attach the machine to the survey on a fixed scope such as `states.by("study")`. Coopr lists all dashboard tables from eligible bindings on the public page. Choose columns and metrics suitable for everyone with the URL, including any individual forecasts or write-in text. Each deployment reads its own committed state.

Start from the [worked ranking and distribution examples](references/ranks-and-forecasts.md) to build a package and check the calculation locally. For other machine commands and scope bindings, see `edsl:edsl-shared-state`.

## Publish and change the link

For a new deployment, choose a slug or use `--show-live-results` alone to use the deployment UUID.

```sh
ep humanize create --survey forecast.ep --live-results-slug firefly-forecast
```

Read `data.live_results_url` and the human survey `data.uuid` from the successful creation receipt. The Python equivalent is `survey.humanize(live_results_slug="firefly-forecast")`. In a Humanize schema file set both `survey.show_live_results` to `true` and `survey.live_results_slug` to the desired slug.

For an existing deployment, use its human survey UUID. The first command publishes or renames the page. The second disables it.

```sh
ep humanize schema set HUMAN_SURVEY_UUID --live-results-slug summer-forecast
ep humanize schema set HUMAN_SURVEY_UUID --no-show-live-results
```

A slug must be unique on the server. Use 1–80 lowercase letters and digits with optional single hyphens between groups. If a name is taken, choose another. After a rename or disable, the old URL stops serving that survey. In Coopr these controls are under **Schema → Survey settings → Live results link**. Use `--completion-results-url URL` when linking to a separately hosted page.

To check the respondent experience, use a test deployment. Open its respondent URL, submit a ballot, follow **View live results**, and compare the displayed change with the ballot. A survey preview does not issue a completion link.
