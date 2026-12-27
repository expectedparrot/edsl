# Assign one arm and shuffle its eligible pages

Ask whether the rider took a bus. Assign one of two arms at random.
In the travel arm, ask everyone about fares and ask only bus riders about
the bus. Shuffle those pages. In the control arm, ask only about the station.
End both arms with a comment box.

## Build from the brief

Draw the arm once with `--sample-size 1`. Put the second order wholly
inside the travel block. Keep every page in that order and skip the bus
page based on the earlier answer. A non-rider assigned to travel still
gets the fares question. Never redraw the arm when a page is skipped.

Run these commands in an empty directory.

```sh
ep surveys create --question-type multiple_choice --question-name rider --question-text "Did you take a bus?" --option Yes --option No --output transit.ep
ep surveys add-question transit.ep --question-type free_text --question-name bus --question-text "How was the bus?"
ep surveys add-question transit.ep --question-type free_text --question-name fare --question-text "What do you think of the fares?"
ep surveys add-question transit.ep --question-type free_text --question-name station --question-text "How was the station?"
ep surveys add-question transit.ep --question-type free_text --question-name finish --question-text "Any comments?"
ep surveys set-block-order transit.ep --name arms --sample-size 1 --blocks '{"travel":["bus","fare"],"control":["station"]}'
ep surveys set-block-order transit.ep --name pages --blocks '{"ride":["bus"],"price":["fare"]}'
ep surveys add-skip-rule transit.ep --question bus --expression "{{ rider.answer }} != 'Yes'"
ep surveys show transit.ep
```

Check that `data.block_order_parents.pages` names `arms` as its parent
order and `travel` as its parent block. The screener and final comment
stay outside both orders. Each arm has probability one half regardless
of the screener answer. For balanced counts across respondents, use the
shared allocator (`ep skills show edsl-shared-state --reference references/balanced-section-shuffles.md`)
for assignment and keep the page skip rule.

## Rehearse both arms

Save this as `paths.json`. The control arm has no inner draw. In the travel
arm, the plan includes both pages even when the rider will skip one.

```json
{"cases":[
  {"name":"ride first","answers":{"rider":"Yes"},"block_order":{"arms":["travel"],"pages":["ride","price"]},"expected_path":["rider","bus","fare","finish"]},
  {"name":"ride last","answers":{"rider":"Yes"},"block_order":{"arms":["travel"],"pages":["price","ride"]},"expected_path":["rider","fare","bus","finish"]},
  {"name":"skip first","answers":{"rider":"No"},"block_order":{"arms":["travel"],"pages":["ride","price"]},"expected_path":["rider","fare","finish"]},
  {"name":"skip last","answers":{"rider":"No"},"block_order":{"arms":["travel"],"pages":["price","ride"]},"expected_path":["rider","fare","finish"]},
  {"name":"control rider","answers":{"rider":"Yes"},"block_order":{"arms":["control"]},"expected_path":["rider","station","finish"]},
  {"name":"control non-rider","answers":{"rider":"No"},"block_order":{"arms":["control"]},"expected_path":["rider","station","finish"]}
]}
```

```sh
ep surveys check-paths transit.ep --cases paths.json
```

When importing a QSF, check the assignments in the import report too.
A source may implement the outer draw with an assignment question
and rules. Test each value of that assignment and each inner order.
