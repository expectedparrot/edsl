# Rehearse conversations and follow-up surveys

Run the installed skill’s `scripts/rounds.py` from its bundle root. To retrieve it separately, use `ep skills show edsl-orchestration --script scripts/rounds.py --human` and save the successful raw output as a Python file. The builder writes to a new directory. It produces two portable experiments and their synthetic response files. The examples use human bindings with local replays. They send no invitations and run no models.

## Take turns and resume

```bash
python scripts/rounds.py rehearsal
ep orchestration validate --file rehearsal/negotiation.json
ep orchestration run --file rehearsal/negotiation.json --responses rehearsal/negotiation-answers.json --output rehearsal/chat
ep orchestration run --file rehearsal/negotiation.json --responses rehearsal/negotiation-answers.json --output rehearsal/chat --resume
ep orchestration check-item rehearsal/chat --step reply --participant Alex --expect-text "I offer 100."
ep orchestration check-item rehearsal/chat --step decide --participant Robin --expect-answers '{"accept":"Yes"}'
```

The first run pauses after Robin’s offer. The second completes three turns. Alex should see Robin’s offer and Alex’s own floor. Robin should see the counteroffer and Robin’s own ceiling. Check saved question text, public state and the final turn count. A refusal still completes the workflow. The answer determines whether the parties agreed.

Use one state scope per conversation. Commit only the speaker and public utterance. Keep each limit in that participant’s traits. For simulated speakers, bind a model per role and check what it can see before running a batch. Inspect messages for voluntary disclosure. The fixed three-turn example does not choose speakers dynamically.

## Follow up with the same respondents

```bash
ep orchestration validate --file rehearsal/follow-up.json
ep orchestration run --file rehearsal/follow-up.json --responses rehearsal/follow-up-answers.json --output rehearsal/panel
ep orchestration check-item rehearsal/panel --step revise --participant P01 --expect-text "510"
ep orchestration check-item rehearsal/panel --step revise --participant P03 --expect-text "840"
```

Reconcile stable pseudonymous IDs across rounds. Reject missing or duplicate IDs before assigning work. The initial answers arrive out of order. P02 participates only in the first round, so the baseline has three responses and the matched analysis has two. Use the same private scope for each person across waves. The example records a reviewed summary entered by an editor. Verify the aggregate separately before release. Here the first-round mean is 680. Neither returning participant should see the other two raw estimates. Do not release small-group summaries that would allow someone to reconstruct a private answer.

The run directory contains the entire roster, responses and private state. Keep it with the study operator. Share only the intended respondent view. In a Delphi study, define quorum, stability and consensus separately before fielding. The example supplies the feedback mechanism only.
