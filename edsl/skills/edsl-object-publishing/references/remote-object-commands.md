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
ep pull survey.ep
```

## Share access

Use a pushed `.ep` package, UUID, object URL or `owner/alias` for `share`,
`shared`, `unshare` and `transfer`. A private object can be shared directly.
Grant only the requested access. Only the owner controls permissions.

| Role | Access |
| --- | --- |
| `viewer` or `view` (default) | Read |
| `commenter` or `comment` | Read and comment |
| `editor` or `edit` | Also change content and metadata |

Repeat `--user` for multiple usernames or emails with the same role. Add
`--no-notify` to `ep share` to suppress notification emails. A direct role overrides the
organization role, so removing direct access can leave organization access.
Check `ep shared survey.ep` afterwards. An invitation to an unregistered
address stays pending until the person signs up.

On push, repeat `--share USER[:ROLE]` for individual grants and use
`--org-role ROLE` for everyone in the organization. A bare user gets viewer
access. In Python use `obj.coop.push(share_with={"alex@example.com": "edit"}, org_role="view")`,
or `obj.coop.share("alex", "comment")` on a pushed object. Inspect with
`obj.coop.permissions()`. Remove access with `obj.coop.unshare("alex")` or
`obj.coop.unshare_with_org()`.

## Transfer ownership

Only transfer when explicitly requested. The recipient needs an account.
Use their username or email. Once ownership changes, the former owner retains
editor access and the new owner controls access.

```bash
ep transfer survey.ep --to new-owner@example.com
```

Within the same organization, ownership changes immediately. Otherwise the
recipient must accept the offer on Expected Parrot. A successful command with
`data.status` equal to `pending` means the offer is outstanding. Report that
and check the owner with `ep shared survey.ep` before reporting completion.
For an alias conflict, ask before retrying with `--drop-alias`, which clears
the alias. The Python equivalent is `obj.coop.transfer_owner("new-owner@example.com")`.

## Local and remote copies

Use `ep <command> --help` for supported flags. The same operations are
available under `ep objects` where applicable. `ep push` and metadata updates
change remote state; command output reports the resulting object metadata.

For local persistence, use the object's `.git.save(...)` interface. Remote
package linkage is retained by `.ep` packages, allowing `ep pull` to update a
linked local package.
