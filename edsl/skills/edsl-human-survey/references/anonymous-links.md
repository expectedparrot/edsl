# Collect responses through an anonymous browser link

Use this setting when the survey should keep responses without attaching an
Expected Parrot account or panel identity. Start with a new deployment.
Save this as `privacy.json`.

```json
{"survey":{"anonymous_link_only":true}}
```

```sh
ep surveys create --question-type free_text --question-name feedback --question-text "How could this service improve?" --output feedback.ep
ep humanize schema validate --survey feedback.ep --schema privacy.json
```

For a QSF import, check `data.anonymous_link_only` and keep the generated
Humanize companion with the survey. A survey-wide `AnonymizeResponse=Yes`
applies from opening, including when a stop repeats the option. A request
confined to one exit needs review. A separate discard rule deletes a
response on the specified exit.

[Qualtrics disables thank-you emails](https://www.qualtrics.com/support/survey-platform/distributions-module/email-distribution/reminder-thank-emails/)
when survey-wide anonymization is on. The source can still have
`EmailThankYou` enabled on an ending. Inspect
`data.inactive_thank_you_emails` for the affected flow IDs. Keep the
on-screen closing message and test each path with an anonymous link.
Do not create an email callback for that switch. An exit-only request
to anonymize answers cannot establish this policy.

Share a public browser link. Login requirements conflict with this setting.
Coopr refuses invitations, agent attempts, handoffs and Prolific attribution
before opening. A signed-in browser can answer without its account being
stored on the response. Check a partial response, refresh, complete and
retake. Open results and check there is no username, contact, account or
Prolific participant association. The browser uses an attempt UUID to resume.
A retake after completion gets a new one.

The setting does not scrub previous records, infrastructure logs, timestamps,
scenarios, uploaded files, authored tracking fields, browser metadata, or
answers. Review them for identifying information, including geography
and external links. Verify that the deployed Coopr accepts and enforces
the setting before inviting respondents.
