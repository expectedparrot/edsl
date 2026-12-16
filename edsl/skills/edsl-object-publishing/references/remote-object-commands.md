# EDSL remote object commands

```bash
ep inspect survey.ep
ep push survey.ep --alias example-survey --description "Example survey" --visibility private
ep metadata survey.ep
ep update-metadata survey.ep --description "Updated description" --visibility unlisted
ep push survey.ep --share collaborator@example.com:edit --org-role view
ep share survey.ep --user collaborator@example.com --role comment
ep share survey.ep --org --role view
ep shared survey.ep
ep unshare survey.ep --user collaborator@example.com
ep unshare survey.ep --org
ep transfer survey.ep --to new-owner@example.com
ep pull survey.ep
```

Roles are `viewer`, `commenter`, and `editor` (or `view`, `comment`, `edit`).
`--org` gives everyone in your org a role; a person's own role overrides it.
Only the owner changes access. `ep transfer` hands the object to another
account holder, and you keep editor access. In Python, `obj.coop` has the same
operations: `push(share_with=..., org_role=...)`, `share`, `unshare`,
`share_with_org`, `permissions`, and `transfer_owner`.

Use `ep <command> --help` for supported flags. The same operations are
available under `ep objects` where applicable. `ep push` and metadata updates
change remote state; command output reports the resulting object metadata.

For local persistence, use the object's `.git.save(...)` interface. Remote
package linkage is retained by `.ep` packages, allowing `ep pull` to update a
linked local package.
