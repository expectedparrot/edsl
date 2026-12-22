# Bundled EDSL skills

Each immediate child directory is one installable skill bundle and contains a
`SKILL.md` plus any local references or scripts. References live in
`references/`; standalone helper scripts live in `scripts/` and must be linked
from that bundle's `SKILL.md`. Supported script types are Python, shell, and
JavaScript/TypeScript source files. These assets ship with this EDSL distribution
so guidance and examples can be maintained alongside the matching implementation.

Use `python -m edsl.skills.check_links` when editing bundles. Internal Markdown
and script links must resolve inside the bundle, and every bundled script must
be linked from its `SKILL.md`. Cross-skill links use `edsl:<name>`;
optional workflow or research links managed by EP Agent use
`ep-agent:<name>` and must be declared in `cross-references.json`.

`ep skills install --target <directory>` installs each complete bundle as a
child of the target directory, including its scripts. Repeat `--skill <name>`
to install only selected bundles; without it, all bundled skills are installed.
Use `ep skills guide <name>` for the bundled overview alone. Both the bare skill
name and its `edsl:` spelling work. For a public package name, both `guide`
and `show` fetch its published workflow. For a bundled skill, `ep skills show <name>`
returns the main file and every transitively linked local Markdown reference.
Fetch one reference with `ep skills show <name> --reference
references/<file>.md`; fetch a script's source with
`ep skills show <name> --script scripts/<file>`. Put worked examples in linked
Markdown references so they ship with the relevant skill and appear in search.
The CLI returns code for inspection; it does not execute bundled scripts.

For unfamiliar tasks and methods, use `ep search "best worst scaling"` and follow
a relevant `data.results[].next_command`. Add `--kind skill --kind package` for
local guidance only.

For scripts needing separate skill and package lists, the existing
`ep skills search "best worst scaling"` interface remains available. Its JSON response
lists bundled skills under `data.results` and public companion packages under
`data.packages`. Each package includes method keywords, its repository, README, raw guide URL
and a `guide_command`. Run it (for example, `ep skills guide Zwill`) to fetch the
package’s workflow over HTTPS before installing anything. JSON includes the
source URL and Markdown content. After installation use the package’s own
`installed_guide_command`, then its `installed_next_command` inside a project
when that field is present. Add `--human` to print the Markdown directly. `--limit` applies to each list. Search works offline using a
release snapshot. Search recognizes related English word forms, so `forecast`
finds `forecasting` and `coded interviews` finds `interview coding`. Multiword
queries can match in any order within a method, description, or skill passage.
When no bundled skill matches directly, search also
checks a heading together with the text beneath it and returns the command to
read the matching file.
To update a listing, edit `packages.json` in [expectedparrot/directory](https://github.com/expectedparrot/directory).
EDSL's **Sync research package catalog** workflow checks directory main daily at
07:17 UTC and can also be run manually from EDSL’s Actions tab on main.
It uses EDSL’s built-in GitHub token to open or update one pull request with
the new snapshot. The organization and repository Actions settings must allow
pull request creation. Users receive the catalog in a release after the update merges.
