# Voice surveys

An ordinary EDSL Survey can be read aloud one question at a time. Each mark uses only the rendered question and the current utterance. A clear answer advances the survey. An unclear answer gets the same question again, with no conversational probes.

English is supported for yes/no, multiple choice, Likert five, linear scale, checkbox, numerical and free text. Choice labels, common yes/no variants, scale labels and short number expressions are matched deterministically. Unrecognized phrasing can require a retry. Free text keeps the transcript. Use short answer labels that sound distinct.

## Invite someone directly, without an extension

Use a separate private ElevenLabs agent for direct phone calls, WhatsApp calls and hands-free browser sessions. Keep the inbound number assigned to its current agent. The invitation already identifies the survey. The interviewer asks whether now is a good time. “Yes” opens question one. Declining ends the call. The first response is never used as a survey answer.

### Configure the invitation agent once

Use the same API origin and workspace secret ID as the survey server. Add `--hosted` for Coopr, or omit it for a single-survey server. The first command below writes a preview locally. The second creates an agent remotely. Use the agent ID it returns as `EDSL_OUTBOUND_AGENT_ID` and keep `ELEVENLABS_API_KEY` in the operator's environment.

```bash
ep humanize voice elevenlabs-config --outbound --hosted --public-url https://api.example.org --secret-id YOUR_SECRET_ID -o invitation.json
ep humanize voice elevenlabs-create --outbound --hosted --public-url https://api.example.org --secret-id YOUR_SECRET_ID
```

Forward the direct agent's HTTPS POST requests to `/api/v0/humanize-voice/v1/outbound/chat/completions` and the interview page's GET requests to `/api/v0/humanize-voice/v1/interview`. For the single-survey server the paths begin with `/v1/`. Keep the Authorization and X-EDSL headers intact. The operator's key needs to read the configured agent and request a call or a signed session. Check the participant notice, provider permissions and costs before fielding.

Use a Humanize survey UUID for a hosted invitation, or replace that argument with `--database calls.db` for the single-survey server. The local database must belong to the running server for that agent. Restart older servers with the updated code before inviting anyone. Hosted invitations work without enabling anonymous dial-in. Pause the survey to stop both kinds of access.

For a personalized hosted link, select the intended `respondent_uuid` from `ep humanize respondents "$HUMAN_SURVEY_UUID" --page 1 --page_size 20` and add `--respondent "$RESPONDENT_UUID"`. Coopr checks the survey, owner and respondent. A respondent list requires the UUID. A single-survey server stores this UUID as an operator-supplied label. Check that the recipient and destination match before sharing or calling. Possession of a link or answering a call does not verify identity. Sign-in requirements still block voice access.

### Hands-free web interview

```bash
ep humanize voice web-link "$HUMAN_SURVEY_UUID" --respondent "$RESPONDENT_UUID"
```

This command requests an [ElevenLabs signed session](https://elevenlabs.io/docs/api-reference/conversations/get-signed-url). The private URL in `data.url` is a single-use credential. Share it only with the intended respondent. It does not send an invitation. Open it in a browser within [15 minutes](https://elevenlabs.io/docs/eleven-agents/customization/authentication), tap **Start interview**, allow microphone access and speak. No Next button is required. The session can continue beyond the start window. The page shows the current prompt and an **End interview** control. A refresh or disconnect can require a fresh link. Keep the original invitation private.

The page loads the [ElevenLabs browser SDK](https://elevenlabs.io/docs/eleven-agents/libraries/java-script) from jsDelivr with a pinned version and integrity hash. Allow microphone access, SDK loading, audio worklets and the signed WebSocket on the page's HTTPS origin. The API key stays with the operator. Session information travels in the URL fragment, which the page clears on load.

### Outbound phone or WhatsApp call

Set `EDSL_PHONE_NUMBER_ID` to the source number's provider ID, and `EDSL_VOICE_TO` to the destination. For [phone](https://elevenlabs.io/docs/api-reference/integrations/twilio/outbound-call), use the imported Twilio number ID and a destination including + and country code. For [WhatsApp](https://elevenlabs.io/docs/eleven-agents/whatsapp/outbound), use the connected WhatsApp Business number ID and numeric WhatsApp user ID. Supply the approved call-permission template and its language. The recipient may receive a permission request before the call can start.

```bash
ep humanize voice call "$HUMAN_SURVEY_UUID" --channel phone
ep humanize voice call "$HUMAN_SURVEY_UUID" --channel whatsapp --template call_permission --language en
```

These commands only preview locally. Append `--confirm` to contact one authorized recipient. An accepted request can still be pending approval or unanswered. Check ElevenLabs before retrying an uncertain send. An unused invitation expires after 15 minutes for phone and web or 24 hours for WhatsApp. Once the first turn arrives, only that conversation may reuse it. Humanize exports `phone`, `whatsapp` or `browser_voice` as the collection interface.

### Zoom audio option

For an eligible Zoom meeting with [Call Out](https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0062038), the host can invite the **inbound** survey number as an audio participant. Turn off the requirement to press 1 to join. After the greeting, the host says the extension and then mutes. Keep one respondent speaking at a time. Every unmuted voice can be interpreted as an answer. Tell everyone about transcription before connecting. This is a manual workflow to test. Automatic joining from a Zoom meeting URL is not implemented.

## Give a Humanize survey a phone extension

On a Coopr deployment with a shared line, open the survey as its owner and choose **Voice collector → Dial-in number → Enable phone access**. Copy the calling instructions. The same controls are available through the CLI. Use the published Humanize UUID, which is different from the underlying Survey object UUID.

```bash
ep humanize voice enable "$HUMAN_SURVEY_UUID"
ep humanize voice status "$HUMAN_SURVEY_UUID"
ep humanize responses "$HUMAN_SURVEY_UUID" --output calls.ep
ep results select --file calls.ep --column agent.collection_interface --column 'answer.*' --limit 5
ep humanize voice disable "$HUMAN_SURVEY_UUID"
```

Check the JSON status and warnings. When enabled and active, call `data.phone_number`, wait for the greeting, then enter `data.extension` followed by # or speak the digits. Enabling twice returns the same six digits. No call is placed by these commands. Disabling retains the extension and existing responses. A paused survey cannot accept new calls.

The extension selects a survey. Anyone who knows it can participate, so use a survey suitable for anonymous public responses. Sign-in, personalized links, grouped pages, timers, custom question JavaScript and unsupported questions can prevent phone access. Use text-only prompts and options. Always test the actual path before fielding. A caller can say “repeat question”, “skip” for an optional answer, or “stop survey”. Try an ambiguous number, a clear correction, a skip rule and an early answer during the scale. Confirm that the caller hears the thank-you and that one completed response appears with `agent.collection_interface` equal to `phone`. Inspect partial attempts separately with `--include-partial`.

ElevenLabs handles speech and may process conversation history. Coopr marks each reply using only the current question and transcript. For unclear single-choice, rating and numerical answers, Coopr can send those two pieces to GPT-5.5 using the survey owner's credits. This includes any answers piped into the question. Humanize stores answers, including free-text transcripts. The call cursor stores a hash of the conversation ID and the current turn for retries. The default agent configuration disables audio recording. Check provider transcript retention and the participant notice before inviting anyone.

### Set up one line per deployment

1. Install the matching EDSL revision on Coopr and apply the backend migration. Set `APP_HUMANIZE_PHONE_NUMBER` to the shared number including + and country code. Set `APP_HUMANIZE_PHONE_TOKEN` to a unique random secret of at least 32 printable ASCII characters without spaces. Without both settings, the control stays hidden and callbacks fail closed.
2. Store that token as a secret in the ElevenLabs workspace. Use the secret ID and the API origin to generate the private agent configuration. Keep token values out of command arguments and files you share.
3. Route HTTPS POST requests at `/api/v0/humanize-voice/v1/chat/completions` to Coopr with authorization and X-EDSL headers intact. Create the agent using the generated configuration or the create command below. Connect the shared inbound line to that agent. Keep the former assignment for rollback.

```bash
ep humanize voice elevenlabs-config --hosted --public-url https://api.example.org --secret-id YOUR_SECRET_ID -o agent.json
ep humanize voice elevenlabs-create --hosted --public-url https://api.example.org --secret-id YOUR_SECRET_ID
```

The first command only writes a preview. The second creates a remote agent and needs a restricted ElevenLabs key. See the API permissions below. No server or API key is needed on the survey owner's computer for hosted calls. The separate web form controls and the single-survey server below are optional.

## Optional recordings in Coopr

Only managed direct invitations support recording. Open **Voice collector → Direct invitation**, choose a voice, enable **Record interviews** if appropriate and save a retention period. Each invitation keeps the settings it was issued with. The dial-in line and CLI invitation commands use unrecorded agents.

For an operator setting up a separate recorded agent, generate the JSON locally first.

```bash
ep humanize voice elevenlabs-config --hosted --outbound --voice-id YOUR_VOICE_ID --record-days 7 --public-url https://api.example.org --secret-id YOUR_SECRET_ID -o recorded-agent.json
```

Use 7, 30 or 90 days. Omit `--record-days` for the matching unrecorded agent. Configure the agent IDs in Coopr as described in its `docs/humanize-phone.md`. Never attach the recorded agent to a shared line.

Recording starts on connection. Obtain prior permission before placing a recorded phone or WhatsApp call. The web link requires agreement before connecting. The spoken notice asks for a second confirmation before opening a response. A decline ends the interview. ElevenLabs may retain the opening even if the participant declines. The owner can play linked audio via **Responses → Listen** until it expires. Exported answers do not include the recording link. Provider retention does not delete the saved survey answers.

## Rehearse a call offline

```bash
ep surveys create --question-type numerical --question-name days --question-text "How many days did you work from home last week?" -o work.ep
ep surveys add-question work.ep --question-type free_text --question-name change --question-text "What would you change about your schedule?"
ep validate --file work.ep
printf '%s\n' '["Two or three.", "Two and a half.", "Fewer meetings."]' > replies.json
ep humanize voice rehearse --survey work.ep --responses replies.json
```

Rehearsal supplies “start” after the greeting. Begin the replies file with the first survey answer. Inspect `data.prompts`, `data.attempts`, `data.answers`, `data.unused_replies` and `data.call_status`. The example should re-ask once and save 2.5. Use an empty string to simulate silence. Rehearsal needs no API keys and makes no calls.

## Run a single survey on your own server

[ElevenLabs Agents](https://elevenlabs.io/docs/eleven-agents/overview) handles the live call, detects when someone finishes speaking, transcribes their reply and reads the next prompt aloud. EDSL serves as the [custom LLM endpoint](https://elevenlabs.io/docs/eleven-agents/customization/llm/custom-llm). It uses the latest transcript and the current question to mark the answer, apply survey rules and return the next words to speak. ElevenLabs can send earlier messages in the request. EDSL ignores them for marking. By default the endpoint makes no model calls. Enable Coopr validation for a second pass on unclear replies.

### Start the EDSL endpoint

Give the server a strong random `EDSL_VOICE_TOKEN` through its environment. Use a separate secret for each deployment. Keep credentials out of files you share, command arguments, request logs and URLs.

```bash
ep humanize voice serve --survey work.ep --database calls.db --port 8080
```

ElevenLabs is the default provider. Forward HTTPS POST requests at `/v1/chat/completions` to the same path on `127.0.0.1:8080`. Preserve the Authorization and X-EDSL headers and allow streaming responses. Use one Survey revision per database. The server checks the bearer token and uses the conversation ID and turn counter to avoid double submissions. It needs no ElevenLabs API key or Twilio credentials.

### Validate unclear speech through Coopr

Add `--coopr-validation` to `serve` or `rehearse` to use the same GPT-5.5 model as Coopr’s Humanize assistant through the authenticated Coopr inference service. This option uses Expected Parrot credits, including in rehearsal. Check `ep auth status` and `ep check` first.

```bash
ep humanize voice serve --survey work.ep --database calls.db --extension 101 --coopr-validation
```

Clear replies are marked directly. For an unclear single choice, number or rating, the service can send the current rendered prompt and latest transcript to Coopr and OpenAI. This can include earlier answers intentionally piped into the question. No caller number, audio or chat history is included. The request sets `store` to false and omits the cache key. Review your data handling and participant notice before fielding.

GPT-5.5 selects a short quote from the transcript. EDSL checks that the quote occurs in the reply, parses it and validates the answer against the question. Accepted extractions have `validation_model` and `quote` in the attempt history. An invalid or missing quote, timeout or service failure triggers the normal clarification policy. Free text and checkboxes stay on the direct path. A quote can still miss context, so review examples before using this for a study.

### Configure a private agent

For API setup, use a restricted `ELEVENLABS_API_KEY` with Agents (Conversational AI) Write (`convai_write`) in the target workspace. [Write includes Read](https://elevenlabs.io/docs/changelog/2026/12/14). This command uses the [agent creation endpoint](https://elevenlabs.io/docs/api-reference/agents/create) and optionally the [workspace secret endpoint](https://elevenlabs.io/docs/api-reference/workspace/secrets/create). It makes no standalone speech synthesis, transcription or voice library requests.

Replace the example with your own HTTPS origin. Run this once to store `EDSL_VOICE_TOKEN` in ElevenLabs and create the agent. The command returns the secret ID and agent ID. It does not dial a respondent.

```bash
ep humanize voice elevenlabs-create --public-url https://calls.example.org --create-secret
```

To reuse an existing workspace secret, replace `--create-secret` with `--secret-id YOUR_SECRET_ID`. Use the ID only. Pass `--voice-id YOUR_VOICE_ID` to choose a voice or keep the provider default. If setup times out, check the workspace before retrying to avoid duplicate resources.

For a local preview, generate the same configuration without making API requests. You can also use the file as a guide for manual dashboard setup.

```bash
ep humanize voice elevenlabs-config --public-url https://calls.example.org --secret-id YOUR_SECRET_ID -o agent.json
```

Use `https://calls.example.org/v1` as the custom model URL. ElevenLabs appends `/chat/completions` to it. Keep the generated greeting, [dynamic headers](https://elevenlabs.io/docs/eleven-agents/customization/personalization/dynamic-variables) and end-call tool. Speculative turns and backup models are disabled to prevent early submissions or unscripted questions. The agent requests authentication and disables audio recording. Transcript storage and provider retention settings still apply.

### Connect a channel

- For ordinary calls, assign the agent to an imported [phone number](https://elevenlabs.io/docs/eleven-agents/phone-numbers/twilio-integration/native-integration) or [SIP trunk](https://elevenlabs.io/docs/eleven-agents/phone-numbers/sip-trunking) in ElevenLabs.
- For [WhatsApp Business](https://elevenlabs.io/docs/eleven-agents/whatsapp), link the account to ElevenLabs, enable calling and assign the same agent. Phone and WhatsApp callers speak throughout the survey without a browser or Next button.
- For a browser session, use the ElevenLabs dashboard to test the agent or use the [ElevenLabs widget](https://elevenlabs.io/docs/eleven-agents/customization/widget) with a [signed URL](https://elevenlabs.io/docs/eleven-agents/customization/authentication) generated by your server. A service that issues signed URLs needs its own ElevenLabs credentials. Never expose an API key in browser code.

The caller hears a transcript notice and says “start” to get the first question. Say “repeat question” to hear it again, “skip” to decline or “stop survey” to end. The default allows two clarifications for an unclear answer. Set `--max-clarifications` from 0 to 5. Exhaustion ends the survey as incomplete. Use short, self-contained questions with forward routing. Try a test call and inspect the exported answers before fielding.

### Ask for an extension

For one survey on a dial-in line, choose an extension of one to ten digits. Preserve leading zeros. Start the server with `--extension` and use `--ask-extension` when creating or configuring its agent.

```bash
ep humanize voice serve --survey work.ep --database calls.db --extension 101
ep humanize voice elevenlabs-config --public-url https://calls.example.org --secret-id YOUR_SECRET_ID --ask-extension -o agent.json
```

Callers enter `101#` after the greeting or say “one zero one”. The extension replaces “start” and is excluded from EDSL survey answers. An incorrect extension prompts a retry. The same clarification limit applies before the first question. The agent requests [keypad input](https://elevenlabs.io/docs/eleven-agents/customization/multimodal-input) with digit redaction in stored transcripts. Spoken digits may appear in provider transcripts. Use a spoken extension on channels without keypad support. Treat the extension as a routing code. It does not verify a caller's identity.

## Use Twilio directly

Install the optional `voice` extra, for example with `pip install -e '.[voice]'` in a checkout. Give the server a `TWILIO_AUTH_TOKEN` through its environment. Keep the token out of survey files, URLs and command arguments.

```bash
ep humanize voice serve --provider twilio --survey work.ep --database calls.db --public-url https://calls.example.org --port 8080
```

Run one instance behind an HTTPS proxy that forwards `/voice` and `/voice/*` to `127.0.0.1:8080`. Replace the example origin with your exact external origin. Set the Twilio number's incoming voice webhook or the WhatsApp sender's Voice TwiML application's Request URL to `https://calls.example.org/voice` with method POST. The service checks the Twilio signature against that origin. See [Twilio Voice webhooks](https://www.twilio.com/docs/usage/webhooks/voice-webhooks) and [WhatsApp Business Calling](https://www.twilio.com/docs/voice/whatsapp-business-calling).

These are inbound live calls. No browser, keypad, outgoing dialer or WhatsApp chat is involved. The caller hears the question and speaks after the prompt. Twilio [Gather](https://www.twilio.com/docs/voice/twiml/gather) transcribes each reply. A three-second pause ends the reply. Say “repeat question” to hear it again, “skip” to decline or “stop survey” to end the call. Avoid using these commands as answer labels. An explicit “don't know” or refusal option is marked when matched. Otherwise a refusal leaves the answer missing. A route that cannot evaluate a missing answer ends the call as incomplete. Design explicit routes for eligibility and consent.

The default is two re-asks for unclear answers, low recognition confidence or silence. Set `--max-clarifications` from 0 to 5. Exhaustion ends the call as incomplete. Calls use the local Survey, including its routing, piped answers and option order. Supply a self-contained survey with forward routes, short plain-text questions and no scenario placeholders, media or scale direction randomization. Browser schema settings are separate.

### Use ElevenLabs speech synthesis with direct Twilio calls

For this optional integration, set a separate `ELEVENLABS_API_KEY` with Text to Speech access in the server environment and add `--elevenlabs-voice-id YOUR_VOICE_ID` to the serve command. The [ElevenLabs speech API](https://elevenlabs.io/docs/api-reference/text-to-speech/convert) receives each rendered prompt, including any earlier answers intentionally piped into its text. Twilio still transcribes replies. Repeated prompts can reuse audio for up to ten minutes in memory. Treat the opaque media links as private and exclude them from proxy logs. Synthesis failure or timeout falls back to Twilio speech.

## Export answers from either call provider

```bash
ep humanize voice results --survey work.ep --database calls.db -o calls.ep
ep validate --file calls.ep
ep results select --file calls.ep --column agent.collection_interface --column answer.days
```

Use the same Survey revision and database. A local SQLite database holds call state, answers and transcripts, separate from hosted Humanize responses. Only completed calls export by default. Use `--include-partial` to include stopped, interrupted and in-progress calls. Check `agent.voice_status` and each Result's `metadata["voice_attempts"]` for prompts, transcripts, timestamps and marking outcomes. Keep the database and exported packages private. EDSL stores no caller number or raw call audio. Provider processing, billing and data retention apply.

## Offer separate browser form controls

These form controls use the browser's speech synthesis and Coopr's transcription service. For a full ElevenLabs session, use the agent above. With matching EDSL and Coopr versions, enable `survey.voice.enabled` in a Humanize schema or use the CLI.

```bash
ep humanize schema create --survey work.ep --voice --max-clarifications 2 -o web.json
ep humanize schema validate --survey work.ep --schema web.json
```

On a supported single-question page the respondent can opt into **Answer by voice**, listen, record, and press **Stop and submit**. The browser reads the wording and choices, unless `--no-read-options` suppresses the choices. Coopr transcribes the recording and marks it against the question served to that respondent. Clear answers go through the usual page validation and submission. Respondents can switch back to the form. For an unclear answer beyond the retry limit, refusal or service failure, the form remains available. Multi-item pages, media questions and conversational interviews keep their existing controls.
