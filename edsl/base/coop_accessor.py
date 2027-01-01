"""``obj.coop``: who can open an object on Coop, and who owns it.

On an instance it acts on that object's Coop copy: the uuid ``push`` remembered,
or the one an ``.ep`` package records::

    survey.coop.push(share_with={"a@x.com": "edit"}, org_role="view")
    survey.coop.share("b@x.com", "comment")
    survey.coop.transfer_owner("c@x.com")

On a class it takes an identifier: ``Survey.coop.share(uuid, "a@x.com")`` or
``Survey.coop.at(uuid).permissions()``.
"""

from __future__ import annotations

import weakref
from typing import Any, Mapping, NamedTuple, Optional, Union
from uuid import UUID

# ``org_role=UNSET`` leaves org access alone; ``None`` removes it.
UNSET: Any = object()


def _coop_client(expected_parrot_url: Optional[str] = None):
    from edsl.coop import Coop

    return Coop(url=expected_parrot_url)


class CoopCopy(NamedTuple):
    uuid: str
    expected_parrot_url: Optional[str]


# Kept outside the objects: some, like questions, serialize their __dict__.
_coop_copies: dict[int, CoopCopy] = {}


def remember_coop_object(
    obj, object_uuid: Optional[str], expected_parrot_url: Optional[str] = None
) -> None:
    """Keep the uuid (and server) of ``obj``'s Coop copy for ``obj.coop``."""
    if not object_uuid:
        return
    key = id(obj)
    if key not in _coop_copies:
        try:
            weakref.finalize(obj, _coop_copies.pop, key, None)
        except TypeError:
            return
    _coop_copies[key] = CoopCopy(str(object_uuid), expected_parrot_url)


def remembered_coop_object(obj) -> Optional[CoopCopy]:
    return _coop_copies.get(id(obj))


def _git_package(obj):
    """``obj.git`` when ``obj`` is bound to an ``.ep`` package, else None."""
    git = getattr(type(obj), "git", None) and getattr(obj, "git", None)
    if git is None or getattr(git, "worktree_path", None) is None:
        return None
    return git if hasattr(git, "_read_coop_info") else None


def _package_uuid(git) -> Optional[str]:
    from edsl.base import git_package as gitpkg

    coop_info = git._read_coop_info() or {}
    manifest = gitpkg.read_manifest_file(git.worktree_path)
    return coop_info.get("uuid") or manifest.get("object_uuid")


class CoopDescriptor:
    """Has no ``__set__``, so an instance attribute named ``coop`` (a Cache's
    client) still shadows it."""

    def __get__(self, obj, objtype=None):
        if obj is None:
            return ClassCoopAccessor(objtype)
        return InstanceCoopAccessor(obj)


class BoundCoopAccessor:
    """Sharing and ownership for one Coop object."""

    def __init__(
        self,
        url_or_uuid: Union[str, UUID, None] = None,
        expected_parrot_url: Optional[str] = None,
    ) -> None:
        self._url_or_uuid = url_or_uuid
        self._expected_parrot_url = expected_parrot_url

    def _target(self) -> Union[str, UUID]:
        return self._url_or_uuid

    def _server(self) -> Optional[str]:
        return self._expected_parrot_url

    def _client(self):
        return _coop_client(self._server())

    def permissions(self) -> dict:
        """Who can access it and with which role; see ``Coop.get_permissions``."""
        return self._client().get_permissions(self._target())

    def update_permissions(
        self,
        users: Optional[Mapping[str, Optional[str]]] = None,
        org_role: Optional[str] = UNSET,
        notify: bool = True,
        notify_org: bool = True,
    ) -> dict:
        """Set several people's roles and the org's in one call; a role of
        None removes that access. Leave ``org_role`` out to keep org access."""
        return self._client().update_permissions(
            self._target(),
            users=users,
            org_role=org_role,
            notify=notify,
            notify_org=notify_org,
        )

    def share(self, username_or_email: str, role: str = "viewer", notify: bool = True) -> dict:
        """Give one person a role: viewer, commenter or editor."""
        return self._client().share(self._target(), username_or_email, role, notify)

    def unshare(self, username_or_email: str) -> dict:
        """Remove one person's direct access."""
        return self._client().unshare(self._target(), username_or_email)

    def share_with_org(self, role: Optional[str] = "viewer", notify: bool = True) -> dict:
        """Give everyone in your org a role; None removes org access."""
        return self._client().share_with_org(self._target(), role, notify)

    def unshare_with_org(self) -> dict:
        """Remove your org's access."""
        return self.share_with_org(None)

    def transfer_owner(self, new_owner_email: str, drop_alias: bool = False) -> dict:
        """Make another Expected Parrot user the owner; you keep editor access.
        Someone outside your org has to accept first."""
        return self._client().transfer_ownership(
            self._target(), new_owner_email, drop_alias=drop_alias
        )


class ClassCoopAccessor:
    """``Survey.coop``: the same methods, given the object's uuid or URL first."""

    def __init__(self, objtype) -> None:
        self._objtype = objtype

    def at(
        self, url_or_uuid: Union[str, UUID], expected_parrot_url: Optional[str] = None
    ) -> BoundCoopAccessor:
        return BoundCoopAccessor(url_or_uuid, expected_parrot_url)

    def permissions(self, url_or_uuid: Union[str, UUID]) -> dict:
        return self.at(url_or_uuid).permissions()

    def update_permissions(self, url_or_uuid: Union[str, UUID], **changes) -> dict:
        return self.at(url_or_uuid).update_permissions(**changes)

    def share(self, url_or_uuid: Union[str, UUID], username_or_email: str, role: str = "viewer", notify: bool = True) -> dict:
        return self.at(url_or_uuid).share(username_or_email, role, notify)

    def unshare(self, url_or_uuid: Union[str, UUID], username_or_email: str) -> dict:
        return self.at(url_or_uuid).unshare(username_or_email)

    def share_with_org(self, url_or_uuid: Union[str, UUID], role: Optional[str] = "viewer", notify: bool = True) -> dict:
        return self.at(url_or_uuid).share_with_org(role, notify)

    def unshare_with_org(self, url_or_uuid: Union[str, UUID]) -> dict:
        return self.at(url_or_uuid).unshare_with_org()

    def transfer_owner(self, url_or_uuid: Union[str, UUID], new_owner_email: str, drop_alias: bool = False) -> dict:
        return self.at(url_or_uuid).transfer_owner(new_owner_email, drop_alias)


class InstanceCoopAccessor(BoundCoopAccessor):
    """``obj.coop``: acts on ``obj``'s own Coop copy."""

    def __init__(self, obj) -> None:
        super().__init__()
        self._obj = obj

    def _server(self) -> Optional[str]:
        """The server of the remembered copy, read with its uuid on every call,
        so an accessor kept across pushes follows the latest one."""
        remembered = remembered_coop_object(self._obj)
        return remembered.expected_parrot_url if remembered else None

    @property
    def uuid(self) -> Optional[str]:
        """The Coop uuid of this object; None if it was never pushed."""
        remembered = remembered_coop_object(self._obj)
        if remembered:
            return remembered.uuid
        git = _git_package(self._obj)
        return _package_uuid(git) if git is not None else None

    def _package_identifier(self) -> Optional[str]:
        """An older package's Coop URL, for coop info that has no uuid."""
        git = _git_package(self._obj)
        coop_info = git._read_coop_info() if git is not None else None
        return git._coop_identifier(coop_info) if coop_info else None

    def _target(self) -> str:
        identifier = self.uuid or self._package_identifier()
        if identifier:
            return identifier
        from edsl.coop.exceptions import CoopValueError

        name = type(self._obj).__name__
        raise CoopValueError(
            f"This {name} isn't on Coop yet. Push it with obj.coop.push(), "
            f"or name the object: {name}.coop.at(uuid)."
        )

    def push(
        self,
        description: Optional[str] = None,
        alias: Optional[str] = None,
        visibility: Optional[str] = None,
        share_with: Optional[Mapping[str, str]] = None,
        org_role: Optional[str] = None,
        owner_email: Optional[str] = None,
        expected_parrot_url: Optional[str] = None,
        force: bool = False,
        message: str = "",
    ):
        """Push it to Coop, share it, and optionally hand it to a new owner.

        Args:
            share_with: ``{username_or_email: role}``; roles are viewer,
                commenter and editor (or view, comment, edit).
            org_role: The role everyone in your org gets.
            owner_email: Make this user, who has to be in your org, the owner;
                you keep editor access. An ``.ep`` package is offered to
                anyone else, who becomes the owner once they accept.
            visibility: private (the default for a new object), unlisted or public.

        An ``.ep`` package goes through ``obj.git.coop_push`` (``message`` is
        its commit message) and returns its result, with the new
        ``permissions`` when it shared and the ``transfer`` when it named an
        owner; anything else returns ``Coop.push``'s.
        """
        git = _git_package(self._obj)
        if git is not None:
            return self._push_package(
                git, description, alias, visibility, share_with, org_role, owner_email,
                expected_parrot_url, force, message,
            )
        sharing = {"share_with": share_with, "org_role": org_role, "owner_email": owner_email}
        result = _coop_client(expected_parrot_url).push(
            self._obj,
            description=description,
            alias=alias,
            visibility="private" if visibility is None else visibility,
            force=force,
            **{key: value for key, value in sharing.items() if value},
        )
        remember_coop_object(self._obj, result.get("uuid"), expected_parrot_url)
        return result

    def _push_package(
        self, git, description, alias, visibility, share_with, org_role, owner_email,
        expected_parrot_url, force, message,
    ):
        from edsl.coop.coop_sharing import check_push_roles

        check_push_roles(share_with, org_role)
        result = git.coop_push(
            description=description,
            alias=alias,
            visibility=visibility,
            expected_parrot_url=expected_parrot_url,
            force=force,
            message=message,
        )
        object_uuid = result["coop_info"]["uuid"]
        remember_coop_object(self._obj, object_uuid, expected_parrot_url)
        if share_with or org_role:
            result["permissions"] = self._client()._share_on_push(
                object_uuid, share_with, org_role
            )
        if owner_email:
            result["transfer"], package_update = self._transfer_and_commit(
                owner_email, drop_alias=True
            )
            result.update(package_update)
        return result

    def transfer_owner(self, new_owner_email: str, drop_alias: bool = False) -> dict:
        """Make another Expected Parrot user the owner; you keep editor access.
        Someone outside your org is offered it and has to accept (``status``
        is "pending" until then).

        An ``.ep`` package commits its refreshed Coop info (owner, alias URL)
        once the owner has changed, unless it is a survey with a git repo.
        """
        return self._transfer_and_commit(new_owner_email, drop_alias)[0]

    def _transfer_and_commit(self, new_owner_email: str, drop_alias: bool) -> tuple[dict, dict]:
        """The transfer, and for an ``.ep`` package whose owner changed, its new
        ``coop_info`` and commit, shaped like ``coop_push``'s result."""
        result = super().transfer_owner(new_owner_email, drop_alias)
        if result.get("status") == "pending":
            return result, {}
        from edsl.base.git_catch_up import covered_uuid

        git = _git_package(self._obj)
        coop_info = git._read_coop_info() if git is not None else None
        if not coop_info:
            return result, {}
        coop_info.update(git._remote_coop_info(self._server(), coop_info=coop_info))
        if covered_uuid(git):  # its shared git repo would not have the commit
            return result, {"coop_info": coop_info}
        commit_info = git._write_coop_info_and_commit(
            coop_info, message=f"Transfer ownership to {new_owner_email}"
        )
        return result, {"coop_info": coop_info, **commit_info}
