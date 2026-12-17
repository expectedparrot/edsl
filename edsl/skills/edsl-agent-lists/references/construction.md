# AgentList construction

## Python

```python
from edsl import Agent, AgentList

agents = AgentList([
    Agent(name="Alice", traits={"age": 25, "occupation": "teacher"}),
    Agent(name="Bob", traits={"age": 35, "occupation": "doctor"}),
])
agents.git.save("agents.ep")
```

`name` is a reserved `Agent` constructor argument. Do not put it in `traits`.
Agent lists can also carry shared instructions; keep per-agent variation in
traits.

## CLI import

```bash
ep agents create --from-csv people.csv --output agents.ep
ep agents create --from-csv people.csv --name-field name --output agents.ep
ep agents create --from-xlsx people.xlsx --sheet Sheet1 --name-field respondent_id --output agents.ep
```

Excel text cells retain leading zeros and codes such as `NA` when used as names or traits. A numeric cell displayed as `007` imports as the number 7.

Use `ep agents create --help` for supported sources and transformations. Check
the output with `ep inspect agents.ep` or `AgentList.git.load("agents.ep")`.

For a handoff from a larger roster, select the permitted fields when creating the list. A new output path gives the recipient a package whose history starts with the selected fields.

```sh
ep agents create --from-csv outreach.csv --name-field badge_id --select district --select shift --output vendor-panel.ep
```

This stores the badge as the agent name and district and shift as traits. The same options work with `--from-xlsx`. Saving over an existing `.ep` retains its earlier commits.

## Reduce a saved panel

To keep the same respondents and their directions in a smaller simulation panel, include the agent fields alongside the desired traits:

```sh
ep agents transform panel.ep --select role --keep name --keep instruction --output briefing.ep
```

Repeat `--keep` for each additional trait. EDSL carries its codebook description with it.
