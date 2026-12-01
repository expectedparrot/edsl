# Observe people attempting an interface task

Design a task-based usability test with observable success, recorded friction, and a way to verify fixes.

Specify the user’s starting state, goal, device, and observable finish. Write the task in the user's words without naming the control they must find. Decide how to record abandonment and assistance. Use a resettable fixture so each participant starts with the same opportunity.

For “Move my delivery to Friday,” success means the confirmed order actually shows Friday. A click on the calendar is intermediate evidence. Distinguish screenshot impressions from interactive task completion. For automated walkthroughs, the uxtest package can preserve actions and screenshots.

Return a task-by-participant table including failures, the first point of confusion, and a trace or screenshot for each substantive finding. Prioritize changes by impact on task success, then repeat the same task after the fix. Identify whether observations came from people or simulated users.
