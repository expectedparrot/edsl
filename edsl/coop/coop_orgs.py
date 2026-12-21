"""Self-serve org management: create an org and manage who is on it.

Every call needs the account to hold the ``edsl-org-management`` feature flag;
without it the server answers 403. A user belongs to at most one org, so
someone already on an org cannot create another. Members are added by the
email of an existing Expected Parrot account and join as plain users.
"""

from typing import Iterable, Optional, Union
from uuid import UUID

OrgId = Union[str, UUID]


class CoopOrgsMixin:
    """Org creation and membership, mixed into ``Coop``."""

    def _org_request(
        self,
        uri: str,
        method: str,
        payload: Optional[dict] = None,
        params: Optional[dict] = None,
    ) -> dict:
        response = self._send_server_request(
            uri=uri, method=method, payload=payload, params=params
        )
        self._resolve_server_response(response)
        return response.json()

    def create_org(self, name: str, company_name: str = "") -> dict:
        """Create an org owned by the caller, who joins it as an admin.

        Returns:
            dict: ``message`` and ``org`` (id, name, company_name, is_owner,
            member_count, created_ts).
        """
        return self._org_request(
            "api/v0/orgs",
            "POST",
            payload={"name": name, "company_name": company_name},
        )

    def list_orgs(self) -> list:
        """The orgs the caller administers, each as ``create_org`` describes it."""
        return self._org_request("api/v0/orgs", "GET")["orgs"]

    def get_org(
        self,
        org_id: OrgId,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 100,
    ) -> dict:
        """An org's details and one page of its members, owner first.

        ``search`` matches a member's email or username. Each member has
        ``id`` (the seat id other member calls take), email, username, role,
        is_owner and joined_ts.
        """
        params = {"page": page, "page_size": page_size}
        if search:
            params["search_query"] = search
        return self._org_request(f"api/v0/orgs/{org_id}", "GET", params=params)

    def update_org(
        self, org_id: OrgId, name: str, company_name: Optional[str] = None
    ) -> dict:
        """Rename an org. A ``company_name`` of None leaves it unchanged."""
        payload = {"name": name}
        if company_name is not None:
            payload["company_name"] = company_name
        return self._org_request(f"api/v0/orgs/{org_id}", "PATCH", payload=payload)

    def add_org_members(self, org_id: OrgId, emails: Iterable[str]) -> dict:
        """Seat existing accounts on an org by email.

        Returns:
            dict: ``message``, ``added``, ``already_members`` and ``not_added``
            (no account, or already on another org).
        """
        return self._org_request(
            f"api/v0/orgs/{org_id}/members",
            "POST",
            payload={"emails": list(emails)},
        )

    def remove_org_member(self, org_id: OrgId, member_id: OrgId) -> dict:
        """Take a member's seat off an org. The owner cannot be removed."""
        return self._org_request(f"api/v0/orgs/{org_id}/members/{member_id}", "DELETE")

    def set_org_member_role(self, org_id: OrgId, member_id: OrgId, role: str) -> dict:
        """Make a member an ``admin`` or a plain ``user``. The owner's role is fixed."""
        return self._org_request(
            f"api/v0/orgs/{org_id}/members/{member_id}/role",
            "PATCH",
            payload={"role": role},
        )

    def transfer_org_ownership(self, org_id: OrgId, new_owner_email: str) -> dict:
        """Hand an org to another of its members. Only the owner can."""
        return self._org_request(
            f"api/v0/orgs/{org_id}/owner",
            "POST",
            payload={"new_owner_email": new_owner_email},
        )
