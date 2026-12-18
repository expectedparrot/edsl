# Conditional follow-ups in shuffled blocks

## Keep each follow-up with its screener as the blocks move

Ask about bus and train use in random order. After each Yes, ask what
could be improved about that service. Finish with a general comment.

To keep a follow-up with its screener, put both in one block. Give each visit its own
answer keys even when the wording repeats. Shuffle the two blocks and
preserve the question order inside each one. The skip rule describes
when to hide a question, so use `!= 'Yes'` for a Yes-only follow-up.

```sh
ep surveys create --question-type multiple_choice --question-name bus --question-text "Did you take a bus?" --option Yes --option No --output travel.ep
ep surveys add-question travel.ep --question-type free_text --question-name bus_detail --question-text "What could improve the bus service?"
ep surveys add-question travel.ep --question-type multiple_choice --question-name train --question-text "Did you take a train?" --option Yes --option No
ep surveys add-question travel.ep --question-type free_text --question-name train_detail --question-text "What could improve the train service?"
ep surveys add-question travel.ep --question-type free_text --question-name finish --question-text "Any other comments?"
ep surveys set-block-order travel.ep --name services --blocks '{"road":["bus","bus_detail"],"rail":["train","train_detail"]}'
ep surveys add-skip-rule travel.ep --question bus_detail --expression "{{ bus.answer }} != 'Yes'"
ep surveys add-skip-rule travel.ep --question train_detail --expression "{{ train.answer }} != 'Yes'"
ep surveys show travel.ep
```

Check `data.question_order.block_order` and the two skip rules. If the brief
requires a draw of only one service, use `--sample-size 1` on the same
order and test only the selected block in each case. For even presentation
across people, run `ep skills show edsl-shared-state --reference references/balanced-randomizers.md`.

## Verify both orders

Save the cases as `paths.json`. Opposite answers catch a rule reading the
other service's answer. The last two cases check that both follow-ups can
appear and both can be skipped.

```json
{"cases":[
  {"name":"bus first","block_order":{"services":["road","rail"]},"answers":{"bus":"Yes","train":"No"},"expected_path":["bus","bus_detail","train","finish"]},
  {"name":"train first","block_order":{"services":["rail","road"]},"answers":{"bus":"No","train":"Yes"},"expected_path":["train","train_detail","bus","finish"]},
  {"name":"both","block_order":{"services":["rail","road"]},"answers":{"bus":"Yes","train":"Yes"},"expected_path":["train","train_detail","bus","bus_detail","finish"]},
  {"name":"neither","block_order":{"services":["road","rail"]},"answers":{"bus":"No","train":"No"},"expected_path":["bus","train","finish"]}
]}
```

```sh
ep surveys check-paths travel.ep --cases paths.json
```

Read the JSON status and warnings after each command. For a human survey,
submit the screener before its follow-up and preview both responses.
If importing a QSF that reuses a group across arms, match the source
question to the answer name in each visit. Confirm that switching arms
cannot make a follow-up read the other arm's answer.

## Read a choice only if its block has already appeared

Suppose the rail section asks about transfers if the rider used the
train today or previously reported taking a bus. For this variation,
replace the `train_detail` skip command above with
`ep surveys add-skip-rule travel.ep --question train_detail --prior-answer bus --expression "{{ train.answer }} != 'Yes' and {{ bus.answer if bus else None }} != 'Yes'"`.
Use a separate transfer prompt for the variation. Declare the bus
section first in the saved survey. Keep each source in its own block.

With bus Yes and train No, rail first hides the prompt and road first
shows it. Train Yes shows it in both orders. Check both orders again
after saving. If a bus answer must always be available, put the bus
question before the shuffle.

## Give a second attempt inside a randomly assigned block

Each visitor gets one fare quiz. If they miss the first question, let them
try again. Ask what was confusing only after two misses. Keep both attempts
and the explanation in the same block. Use a different answer key for each
attempt in each block.

Run this in a fresh directory. The second skip rule checks **both** answers.
If someone goes back and corrects the first answer, an old retry must have
no effect. Here each attempt requires an answer.

```python
from edsl import QuestionMultipleChoice, QuestionFreeText, Survey

fares = {"bus": "2", "train": "4"}
questions, blocks = [], {}
for service in fares:
    first, retry, explain = service, service + "_retry", service + "_why"
    blocks[service + "_quiz"] = [first, retry, explain]
    for key, prefix in [(first, ""), (retry, "Try again. ")]:
        questions.append(QuestionMultipleChoice(
            question_name=key, question_text=prefix + f"How many tokens for the {service}?",
            question_options=["2", "4"],
        ))
    questions.append(QuestionFreeText(question_name=explain, question_text="What was confusing?"))
questions.append(QuestionFreeText(question_name="finish", question_text="Any other comments?"))
survey = Survey(questions)
survey.randomize_block_order("quiz", blocks, sample_size=1)
for service, correct in fares.items():
    first, retry, explain = blocks[service + "_quiz"]
    passed = "{{ " + first + ".answer }} == " + repr(correct)
    survey.add_skip_rule(retry, passed)
    survey.add_skip_rule(explain, passed + " or {{ " + retry + ".answer if " + retry
                         + " else 'None' }} == " + repr(correct))
survey.git.save("quiz.ep", sync_coop=False)
```

Reopen the saved survey with `ep surveys show quiz.ep`. Check both assignments
with `ep surveys check-paths quiz.ep --cases quiz.json` after saving these
cases to `quiz.json`. The first case checks a hidden retry, the second a
successful retry and the last two a second miss in each block.

```json
{"cases":[
  {"name":"first correct","block_order":{"quiz":["bus_quiz"]},"answers":{"bus":"2"},"expected_path":["bus","finish"]},
  {"name":"retry correct","block_order":{"quiz":["train_quiz"]},"answers":{"train":"2","train_retry":"4"},"expected_path":["train","train_retry","finish"]},
  {"name":"two bus misses","block_order":{"quiz":["bus_quiz"]},"answers":{"bus":"4","bus_retry":"4"},"expected_path":["bus","bus_retry","bus_why","finish"]},
  {"name":"two train misses","block_order":{"quiz":["train_quiz"]},"answers":{"train":"2","train_retry":"2"},"expected_path":["train","train_retry","train_why","finish"]}
]}
```
