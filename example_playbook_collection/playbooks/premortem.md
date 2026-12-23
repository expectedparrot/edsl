# Run a prospective failure review

Imagine a specific plan has failed, identify causal paths, and turn preventable failures into actions with owners.

Describe a concrete future failure and date without suggesting the cause. For a workshop plan, provide the failure statement and a prompt for each role. In a workshop, collect reasons independently before discussion. If simulated stakeholders supply reasons, retain their role and flag those reasons for confirmation by the people doing the work. Group duplicate reasons and connect triggering conditions, intermediate failures, and observable consequences.

For a library launching Sunday hours, imagine the trial ended early. A scheduler might point to staffing gaps while a patron points to unpredictable openings. Trace how one could cause the other. Flag where either explanation depends on an assumption.

Give each distinct failure mode an ID. Record causal links as pairs of IDs with a short mechanism, and flag any chain that depends on a single unverified link. Look for a shared upstream cause whose mitigation could interrupt several paths.

Return the causal links and a short risk register. For each priority, name a leading indicator, an owner, a mitigation, and when to act. Where a risk rests on conjecture, propose a cheap check. Keep imagined outcomes clearly separate from incidents that already happened.

## Save and resume

Read any existing project file before making changes. Save `premortem.json` with the imagined failure, independent reasons and their origins, risks, links and actions. Give each record a stable ID. Each link names a cause ID, effect ID, mechanism, status and proposed check. An action can target several risk IDs and needs an owner and trigger. Reopen the file, check for duplicate IDs and missing risk targets and rebuild the register. If someone challenges a link, mark it disputed and retain the risks and actions it connects.
