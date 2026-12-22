# Find where a survey breaks down

Review an existing questionnaire for interpretation, missing response options, burden, and broken paths before fielding it.

Start with the supplied questionnaire, its intended respondents, and the decision it should inform. If the request is a wording review, the questionnaire itself is enough to begin. Walk through a likely respondent, an edge case, and someone who should skip a block. For each path, record the starting answers, expected next question, and actual next question. Mark paths you could only inspect on paper as untested. Check reference periods, units, overlapping options, required answers, and applicability.

Pilot disputed items with a cognitive probe. After respondents answer, ask them to paraphrase the question and describe how they chose a response. If the only evidence is a desk review or simulated interview, label it accordingly. Use `ep skills show edsl-survey-pretesting --reference SKILL.md` to plan the pilot and compare revisions.

For “How often do you commute?” a hybrid worker might count journeys or days. Try “On how many of the past seven days did you travel to work?” Recheck the zero-day branch as well as the wording. Deliver an item-by-item issue list with observed evidence, proposed edits, and unresolved questions for a human pilot.
