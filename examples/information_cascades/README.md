# Do early predictions drown out later evidence?

This is a small adaptation of Lisa Anderson and Charles Holt's [Information Cascades in the Laboratory (1997)](https://econweb.ucsd.edu/~jandreoni/Econ264/papers/Holt%20Anderson%20AER%201997.pdf). Agents make individual predictions in sequence. The only channel between them is the view provided by the EDSL machine.

## Matched paths

Urn R contains two red balls and one blue ball. Urn B has the reverse composition. Agents face equal prior probabilities, observe one draw each with replacement and earn a simulated point for predicting the urn. They never see future draws. No prediction, tie break or strategy is prescribed.

We condition on four possible sequences. Each row has the same evidence as the row next to it in its pair. The second and third draws trade places.

| Two matching draws first | Split opening | Final balance |
|---|---|---|
| RRBBBBB | RBRBBBB | 5 blue, 2 red |
| BBRRRRR | BRBRRRR | 5 red, 2 blue |

This is a controlled test of order dependence. There is no sampled true urn. Each sequence favors the majority color by odds of 8 to 1 given all seven draws, since each same-color draw multiplies its urn's odds by two. We can measure disagreement with that evidence. We cannot score actual accuracy or estimate the population frequency of cascades.

## Manipulation and measures

All boards append exactly one prediction and one verified draw per agent. Only the view changes.

- **Private** shows just the agent's own draw.
- **Choices** adds all earlier predictions.
- **Transparent** adds all earlier draws alongside those predictions.

The main contrast is whether the first two matching draws produce matching predictions that persist through five contrary draws. Also count individual agents following a visible, strict majority of earlier choices when their private draw disagrees. The denominator depends on earlier choices. This descriptive rate can reflect rational learning, imitation or other strategies.

At turns 3 and 7, run two more decisions off the same pre-turn state. One repeats the original request. The other reverses only the current draw. The probes do not enter later histories. Agreement across all three calls is evidence consistent with insensitivity to that private draw. A repeat disagreement exposes ordinary model variability. The strongest signature here combines persistence after both opening predictions match the opening draws with stable predictions at both probe turns. Even that pattern cannot identify a model's reasoning.

## Running

The first command makes 132 fresh Codex decisions, including 48 probes, before any transport retries. It uses the existing participant driver with read-only, ephemeral sessions instructed to use only their packet. Independent sequences can run concurrently. Turns within a sequence are serialized. Add `--resume` to the first command after an interruption to validate and reuse its saved prefix. The second command is offline and replays each event, checks visibility independently, then generates the dashboard, CSV and summary.

```sh
.venv/bin/python -m examples.information_cascades.pilot artifacts/cascades/new --workers 6
.venv/bin/python -m examples.information_cascades.analyze artifacts/cascades/new
```

The output folder contains a plan and one directory per draw path. Each policy JSON contains the machine and all decisions. Each probe uses the same machine as its main history except that the flipped branch changes the current agent's color constant. The diff files compare the serialized policies. The agent receives only the request field, never the operator archive.

The design holds the model, instructions and scoring rule fixed. Each condition has only one main run per sequence. All roles use the same model. Fresh invocations can vary even when their inputs match.
