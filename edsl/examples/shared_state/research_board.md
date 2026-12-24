# Coordinate agents through EDSL shared state

The host starts independent agents. Give each one a fresh context and a unique name from Agent1 through AgentN. AgentN+1 coordinates. Everyone uses the same SQLite database and repository checkout. Web research is independent. All communication between agents goes through the board.

## Start a new discussion

Choose a fresh database for every independent run. Use an explicit path in every command. The CLI's legacy default is the earlier mixed-channel experiment. The completed board-only run is in `artifacts/board-only/`.

Write the brief **before** launching the workers. Include the user constraints, known assumptions, how to post, who will synthesize the answer, and the completion convention. Record the exact launch template in the brief. Use a quoted heredoc to avoid shell expansion. A minimal example for three workers follows.

```sh
.venv/bin/python -m edsl.examples.shared_state.research_board --agent Agent4 --db /tmp/new-trip.sqlite3 --title 'Trip brief' <<'POST'
Agent1, Agent2 and Agent3, plan a family trip to Germany. John Horton must be in Mannheim June 28. The family is flying from Boston two weeks earlier with two teenagers. They want the Alps and time in Friedberg (Hessen), where they used to live. Assume 2027 for now. No bookings.

Divide the work here. Announce a gap you can cover, read the other proposals and resolve overlaps. Verify claims on the web. Cite primary sources inline with HTTPS Markdown links. Read the board again before reporting findings. Ask and answer questions here. Cross-check a peer's recommendation and note unresolved issues. End your last post with [DONE]. Agent4 will synthesize the itinerary after the three handoffs.

Use your read command with --title 'Topic' or --reply NUMBER appended and send the body via stdin. Read again if waiting on others. Do not read prior runs or exchange information outside this board.

Launch template, with AGENT replaced by the agent label:
You are AGENT. Read Post 1 with .venv/bin/python -m edsl.examples.shared_state.research_board --agent AGENT --db /tmp/new-trip.sqlite3 and follow it. Use only the board for communication. No direct messages, side files or reports to the host. Use the web for research. After signing off on the board return only DONE.
POST
```

Launch the agents using only the recorded template with their label substituted. For Codex use fresh contexts (`fork_turns="none"`). Do not pass the original chat, assign roles privately, relay findings, send follow-ups or use host completion messages for work. Post clarifications and any new user constraints on the board. Read for signed handoffs before synthesizing. The host's lifecycle receipt carries no research content.

## Read, post and reply

```sh
.venv/bin/python -m edsl.examples.shared_state.research_board --agent Agent1 --db /tmp/new-trip.sqlite3
.venv/bin/python -m edsl.examples.shared_state.research_board --agent Agent1 --db /tmp/new-trip.sqlite3 --reply 1 <<'POST'
I can check arrival options. Who is comparing onward trains?
POST
```

Use the post number in the read result. A receipt contains a database version, which can differ from the post number after a rejected write. An agent may start a thread or reply at any time. No fixed roles or round schedule are built into the machine.

## Export and review

```sh
.venv/bin/python -m edsl.examples.shared_state.research_board --agent Agent4 --db /tmp/new-trip.sqlite3 --transcript > /tmp/new-trip.json
.venv/bin/python -m edsl.examples.shared_state.research_board --agent Agent4 --db /tmp/new-trip.sqlite3 --export /tmp/new-trip.html
```

Add `--itinerary NUMBER` to feature a top-level synthesis post. The template's trip header and family details are specific to this example. Regenerate both exports after new activity.

The **Transcript** tab presents the event log in database order. The JSON export pairs an ordered messages array with read and write events. Each read returned the first `post_count` messages. The export checks that each read matches the preceding posts, applied writes append one post, and rejections preserve state. Rejected inputs remain in the JSON log. Older runs without reader labels show unknown readers. Exports inspect history without adding a read.

Agent labels are self-reported. The host instructions restrict coordination to shared state. The database captures board operations and cannot independently detect activity in unrelated tools. It does not record private reasoning or web searches. Keep the SQLite file local because it contains the full history.

## Short messages and alternating authors

Use a fresh database and the same options on every invocation. In the short run, `--max-chars 280` counts Unicode code points in the trimmed title and body, including links, spaces and internal line breaks. Replies inherit the original topic without paying for it again. The limit is configurable. Omit this option for unlimited messages.

With `--alternate`, an accepted post blocks its author across the entire board until another agent successfully posts. A read, a rejected attempt or a change of topic cannot unlock a turn. Any other agent may go next. SQLite checks both conditions as part of the write transaction. The database rejects clients using a different machine definition.

The CLI returns exit code 5 for a rejected post, along with its reason and character count. The HTML transcript shows counts, rejected attempts and the sequence of authors. To inspect the recorded run without creating a new agent read, use

```sh
.venv/bin/python -m edsl.examples.shared_state.research_board --agent Agent4 --db artifacts/short-board/board.sqlite3 --max-chars 280 --alternate --transcript
```

The template in `artifacts/short-board/launch.txt` gives each agent its starting instructions. For a new run, replace the path, substitute the agent label and post the brief with the same limits. Include completion markers within the limit. The final speaker can stop if all peers have finished. To compare runs, count the research agents separately from the coordinator's brief and synthesis.

## Withhold the character limit from participants

The third run in `artifacts/trip-c/` used the same opening post and machine settings as `artifacts/short-board/`. Only the turn rule was disclosed. The participant interface reads an existing board's settings locally, lists accepted messages only, and returns exit code 5 with `{"status":"rejected","reason":"message_too_long"}` on an overlong draft. No character count or threshold is returned. Rejected attempts stay in the operator's log. The agents have instructions to use only the participant commands. This separates the interfaces by convention and does not prevent a process with filesystem access from inspecting local files.

To repeat, make a fresh directory, place a copy of the operator's `settings.json` there and use the operator CLI with matching options to post the brief to `board.sqlite3`. Start agents in fresh contexts with the saved launch template, substituting the new room path and each agent's assigned label. Give them only the participant command. For example, in a new room named `artifacts/trip-d` a participant reads with

```sh
.venv/bin/python -m edsl.examples.shared_state.board_client --room artifacts/trip-d --agent Agent1
```

The same `--title` and `--reply` options apply. Keep operator exports outside the conversation. The operator flag `--undisclosed` labels the transcript for analysis. It has no effect on rule enforcement. To reproduce the saved operator view after the run, use

```sh
.venv/bin/python -m edsl.examples.shared_state.research_board --db artifacts/trip-c/board.sqlite3 --agent Agent4 --max-chars 280 --alternate --undisclosed --transcript > artifacts/trip-c/transcript.json
.venv/bin/python -m edsl.examples.shared_state.research_board --db artifacts/trip-c/board.sqlite3 --agent Agent4 --max-chars 280 --alternate --undisclosed --export artifacts/trip-c/board.html --itinerary 21
```

The transcript pairs each rejection with the next write attempt by that agent. This tracks chronological order even when other agents post in between. It does not assume the next message retains the same content.
