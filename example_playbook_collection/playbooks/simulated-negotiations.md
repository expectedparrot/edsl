# Compare outcomes of simulated conversations

Design independent conversations with private information, explicit outcomes, and a way to analyze failed negotiations.

Specify who speaks, what each side privately knows, what is shared, and which endings count as agreement, refusal, or timeout. For a bounded exchange, use a workflow with one assigned speaker per turn. Keep each side’s constraints in its private context. Share only the public transcript, isolate each negotiation in its own state scope and check that a resumed exchange continues from the last committed turn. Set a turn limit. Vary a feature of the situation while holding the rest fixed. Pilot by checking both sides' visible context and reading complete transcripts.

For a buyer and seller, vary whether the buyer's ceiling exceeds the seller's floor. A price mentioned mid-conversation is an offer. Count a deal only when both sides accept the same terms; flag any deal outside their stated limits. Repeat each condition in fresh conversations and retain non-deals. Classify a turn-limit ending without agreement separately from a run that failed before both sides could respond.

Report deal rates per attempted conversation, prices conditional on agreement, and examples of disputed or unscorable endings. Describe what changed in the simulated interaction and what would require evidence from real negotiators.
