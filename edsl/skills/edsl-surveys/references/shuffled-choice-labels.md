# Shuffle choices with repeating labels

A respondent compares two proposed plans. Each plan's name comes from the
respondent's scenario. The names can match. Shuffle the two plans and
keep “Neither” last. Route follow-ups by the chosen plan.

Use one fixed key per option. Give every key a label and keep the keys
in the source order. Use `verbatim` when a label contains supplied text.

```sh
ep surveys create --question-type multiple_choice --question-name pick --question-text "Which plan?" --option first --option second --option neither --option-label 'first={{ scenario.a | verbatim }}' --option-label 'second={{ scenario.b | verbatim }}' --option-label 'neither=Neither' --output plans.ep
ep surveys set-option-randomization plans.ep --question pick --pin-options '{"pick":["neither"]}'
ep surveys add-question plans.ep --question-type free_text --question-name why --question-text "Why that plan?"
ep surveys add-skip-rule plans.ep --question why --expression "{{ pick.answer }} != 'second'"
ep surveys show plans.ep
```

Check `data.questions[0].option_labels` and verify that
`data.option_order_check.verified_fixed_shuffles[0].pinned_slots` puts
`neither` at position 3. To use an earlier response, replace the first
template with `{{ earlier.answer | verbatim }}` and put the question
after that answer is submitted.

The answer is a key. A rule for the second plan uses
`{{ pick.answer }} == 'second'` in either order. In a test interview,
supply a scenario with `a` and `b` both equal to “Standard”. Check that
each radio button takes the intended path, including after a refresh.
Use distinct names in another run to catch reversed labels.

In a QSF import, match each entry in `data.choice_keys` to the question
named by `target`. Its `keys` map links original choice IDs to saved
answers. Keep those IDs when comparing responses across survey versions.
Labels with media, write-ins, hidden choices or unbound inputs need review.
This recipe supports fixed multiple-choice keys without enumeration or
option sampling.
