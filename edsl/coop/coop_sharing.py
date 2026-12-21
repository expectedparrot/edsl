"""Who can open a Coop object: roles for people and the owner's org, and
handing the object to a new owner.

Roles are ``viewer``, ``commenter`` and ``editor``; ``view``, ``comment`` and
``edit`` work too. A person's direct role overrides what their org gives them.
Only the owner changes access or transfers the object. Someone outside the
owner's org has to accept an object before they own it.
"""

from typing import Any, Mapping, Optional, Union
from uuid import UUID

from ..base.coop_accessor import UNSET
from .exceptions import CoopServerResponseError, CoopValueError

ROLES = ("viewer", "commenter", "editor")
ROLE_ALIASES = {
    **{role: role for role in ROLES},
    "view": "viewer",
    "comment": "commenter",
    "edit": "editor",
}


def normalize_role(role: Optional[str]) -> Optional[str]:
    """The full role name for ``role``; None stays None (no access)."""
    if role is None:
        return None
    normalized = ROLE_ALIASES.get(str(role).strip().lower())
    if normalized is None:
        raise CoopValueError(
            f"Unknown role {role!r}. Use viewer, commenter or editor "
            "(or view, comment, edit)."
        )
    return normalized


def require_role(role: Optional[str]) -> str:
    if role is None:
        raise CoopValueError("Give a role, or use unshare to remove access.")
    return normalize_role(role)


def check_push_roles(
    share_with: Optional[Mapping[str, str]], org_role: Optional[str]
) -> None:
    """Fail on a bad role before anything is uploaded."""
    for role in [*(share_with or {}).values(), *([org_role] if org_role else [])]:
        require_role(role)


def _route_is_missing(response) -> bool:
    """A 404 from the router itself, not from a missing object."""
    if response.status_code != 404:
        return False
    try:
        return response.json().get("detail") == "Not Found"
    except ValueError:
        return False


def _find_person(permissions: Mapping[str, Any], username_or_email: str) -> dict:
    wanted = username_or_email.strip().lower()
    people = [*permissions.get("users", []), *permissions.get("pending", [])]
    return next(
        (
            person
            for person in people
            if wanted in {str(person.get(key) or "").lower() for key in ("email", "username")}
        ),
        {},
    )


class CoopSharingMixin:
    """Object permissions and ownership, mixed into ``Coop``."""

    def _object_response(
        self,
        url_or_uuid: Union[str, UUID],
        method: str,
        action: str,
        payload: Optional[dict] = None,
    ):
        object_uuid = self._resolve_to_uuid(url_or_uuid)
        response = self._send_server_request(
            uri=f"api/v0/object/{object_uuid}/{action}",
            method=method,
            payload=payload,
        )
        if _route_is_missing(response):
            raise CoopServerResponseError(
                f"The Expected Parrot server at {self.url} doesn't support "
                "sharing roles or ownership transfer yet.",
                status_code=404,
            )
        self._resolve_server_response(response)
        return response

    def _object_request(
        self,
        url_or_uuid: Union[str, UUID],
        method: str,
        action: str,
        payload: Optional[dict] = None,
    ) -> dict:
        return self._object_response(url_or_uuid, method, action, payload).json()

    def _object_request_no_content(
        self, url_or_uuid: Union[str, UUID], method: str, action: str
    ) -> None:
        self._object_response(url_or_uuid, method, action)

    def get_permissions(self, url_or_uuid: Union[str, UUID]) -> dict:
        """Who can access an object, and with which role.

        Anyone with access can call this.

        Returns:
            dict: ``my_role``; ``can_comment``, ``can_edit``, ``can_share`` and
            ``can_manage``; ``owner`` (username, email); ``visibility``;
            ``org`` (the caller's org and its role, if any); ``org_grants``;
            ``users`` (email, username, role, and the ``org_role`` their orgs
            alone would give); ``pending`` (invited emails without an account).

        Example:
            >>> coop.get_permissions("123e4567-...")  # doctest: +SKIP
            {'my_role': 'owner', 'users': [{'email': 'a@x.com', 'role': 'editor', ...}], ...}
        """
        return self._object_request(url_or_uuid, "GET", "permissions")

    def update_permissions(
        self,
        url_or_uuid: Union[str, UUID],
        users: Optional[Mapping[str, Optional[str]]] = None,
        org_role: Optional[str] = UNSET,
        notify: bool = True,
        notify_org: bool = True,
    ) -> dict:
        """Change several people's roles and the org's role in one call.

        Parameters:
            url_or_uuid: The object's UUID or URL.
            users: ``{username_or_email: role}``; a role of None removes that
                person's direct access. Emails without an account get an invite.
            org_role: The role everyone in your org gets; None removes org
                access. Leave it out to keep org access as it is.
            notify: Email the people given access.
            notify_org: Email your org's members when the org gets access.

        Returns:
            dict: The permissions after the change, as ``get_permissions``.

        Example:
            >>> coop.update_permissions(uuid, users={"a@x.com": "edit"}, org_role="view")  # doctest: +SKIP
        """
        payload = {
            "users": [
                {"user": user, "role": normalize_role(role)}
                for user, role in (users or {}).items()
            ],
            "notify": notify,
            "notify_org": notify_org,
        }
        if org_role is not UNSET:
            payload["org"] = {"role": normalize_role(org_role)}
        if not payload["users"] and "org" not in payload:
            raise CoopValueError("Nothing to change: pass users, org_role or both.")
        return self._object_request(url_or_uuid, "PATCH", "permissions", payload)

    def share(
        self,
        url_or_uuid: Union[str, UUID],
        username_or_email: str,
        role: str = "viewer",
        notify: bool = True,
    ) -> dict:
        """Give one person a role on an object; returns the new permissions.

        Example:
            >>> coop.share(uuid, "alice@example.com", role="edit")  # doctest: +SKIP
        """
        return self.update_permissions(
            url_or_uuid, users={username_or_email: require_role(role)}, notify=notify
        )

    def unshare(self, url_or_uuid: Union[str, UUID], username_or_email: str) -> dict:
        """Remove one person's direct access; returns the new permissions.

        They keep whatever their org gives them.
        """
        return self.update_permissions(url_or_uuid, users={username_or_email: None})

    def share_with_org(
        self,
        url_or_uuid: Union[str, UUID],
        role: Optional[str] = "viewer",
        notify: bool = True,
    ) -> dict:
        """Give everyone in your org a role; None removes org access.

        People shared with directly keep their own role.

        Example:
            >>> coop.share_with_org(uuid, "view")  # doctest: +SKIP
        """
        return self.update_permissions(url_or_uuid, org_role=role, notify_org=notify)

    def transfer_ownership(
        self,
        url_or_uuid: Union[str, UUID],
        new_owner_email: str,
        drop_alias: bool = False,
    ) -> dict:
        """Make another Expected Parrot user the owner.

        Someone in your org becomes the owner at once. Anyone else is offered
        the object and becomes its owner only when they accept. The new owner
        decides who has access; you keep editor access.

        Parameters:
            new_owner_email: Their email or username. They need an account.
            drop_alias: Clear the object's alias if the new owner already uses
                it, instead of failing.

        Returns:
            dict: ``status`` ("transferred", or "pending" until they accept),
            ``owner`` (username, email) now, ``pending_owner`` when pending,
            and the object's ``alias``.
        """
        return self._object_request(
            url_or_uuid,
            "POST",
            "owner",
            {"new_owner_email": new_owner_email, "drop_alias": drop_alias},
        )

    def ownership_offers(self) -> list:
        """Objects offered to you, waiting for you to accept or decline.

        Returns:
            list: dicts with ``object_uuid``, ``object_type``, ``description``,
            ``alias``, ``from_user`` (username, email) and ``created_ts``.
        """
        response = self._send_server_request(
            uri="api/v0/object/transfers", method="GET"
        )
        self._resolve_server_response(response)
        return response.json()

    def accept_ownership(
        self, url_or_uuid: Union[str, UUID], drop_alias: bool = False
    ) -> dict:
        """Become the owner of an object offered to you.

        Parameters:
            drop_alias: Clear the object's alias if you already use it,
                instead of failing.
        """
        return self._object_request(
            url_or_uuid, "POST", "owner/accept", {"drop_alias": drop_alias}
        )

    def decline_ownership(self, url_or_uuid: Union[str, UUID]) -> None:
        """Turn down an object offered to you."""
        self._object_request_no_content(url_or_uuid, "POST", "owner/decline")

    def withdraw_ownership_offer(self, url_or_uuid: Union[str, UUID]) -> None:
        """Withdraw your offer of an object you own."""
        self._object_request_no_content(url_or_uuid, "DELETE", "owner/offer")

    def _share_on_push(
        self,
        url_or_uuid: Union[str, UUID],
        share_with: Optional[Mapping[str, str]] = None,
        org_role: Optional[str] = None,
    ) -> Optional[dict]:
        """Grant push-time access; None when nothing was asked for."""
        if not share_with and not org_role:
            return None
        return self.update_permissions(
            url_or_uuid, users=share_with, org_role=org_role or UNSET
        )

    def _pushed_owner(self, url_or_uuid: Union[str, UUID], owner_email: str) -> dict:
        """The owner after a push that named ``owner_email``; an error if the
        server ignored it."""
        owner = self.get_permissions(url_or_uuid).get("owner") or {}
        names = {str(owner.get(key) or "").lower() for key in ("email", "username")}
        if owner_email.strip().lower() not in names:
            raise CoopServerResponseError(
                f"The object was pushed, but {self.url} didn't make {owner_email} "
                "its owner. The server may not support ownership transfer yet."
            )
        return owner

    def get_object_shared_users(self, url_or_uuid: Union[str, UUID]) -> dict:
        """The people an object is shared with directly.

        Returns:
            dict: ``shared_with`` (username, email, role) and
            ``unregistered_shared_with`` (email, role) for invited emails.
        """
        permissions = self.get_permissions(url_or_uuid)
        return {
            "shared_with": [
                {key: user.get(key) for key in ("username", "email", "role")}
                for user in permissions.get("users", [])
            ],
            "unregistered_shared_with": [
                {key: invite.get(key) for key in ("email", "role")}
                for invite in permissions.get("pending", [])
            ],
        }

    def share_object(
        self,
        url_or_uuid: Union[str, UUID],
        username_or_email: str,
        role: str = "viewer",
    ) -> dict:
        """Share an object with one person by username or email.

        An email without an account gets an invite, and access once they sign up.

        Returns:
            dict: ``message``, and the recipient's ``username`` (if they have an
            account) and ``email``.
        """
        permissions = self.share(url_or_uuid, username_or_email, role)
        person = _find_person(permissions, username_or_email)
        return {
            "message": f"Successfully shared with {username_or_email}.",
            "username": person.get("username"),
            "email": person.get("email", username_or_email),
        }

    def unshare_object(
        self, url_or_uuid: Union[str, UUID], username_or_email: str
    ) -> dict:
        """Remove one person's direct access; returns a ``message``."""
        self.unshare(url_or_uuid, username_or_email)
        return {"message": f"Removed access for {username_or_email}."}
