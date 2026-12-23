#!/usr/bin/env bash
# Run from a fresh working directory. The game and machine use only ep commands.
set -euo pipefail
ep orchestration templates build battle-of-sexes --set rounds=3 --set full_feedback=true --output game.json
ep state init --name alternating --output alternating.json
ep state field alternating.json --name next --type 'text()' --initial '"Opera"'
ep state field alternating.json --name answer --type 'map()' --initial '{}'
ep state command alternating.json --name decide --input 'observation=any()'
ep state effect alternating.json --command decide --set answer 'choose(get(at(get(arg("observation"), "questions"), 0), "question_name") == "action", record(action=field("next")), record(acknowledge="Continue"))'
ep state effect alternating.json --command decide --when 'get(at(get(arg("observation"), "questions"), 0), "question_name") == "action"' --set next 'choose(field("next") == "Opera", "Football", "Opera")'
ep state view alternating.json --field 'answers=field("answer")'
ep orchestration players set --file game.json --participant group-1-player-1 --participant group-1-player-2 --machine alternating.json --output machines.json
ep orchestration validate --file machines.json
ep orchestration run --file machines.json --output machine-run
ep orchestration players set --file machines.json --participant group-1-player-2 --adapter tiny-network-v1 --config network-config.json --initial-state network-state.json --output mixed.json
ep orchestration validate --file mixed.json
ep orchestration run --file mixed.json --players bindings.json --output mixed-run
ep orchestration run --file mixed.json --responses mixed-run/responses.json --output replay
