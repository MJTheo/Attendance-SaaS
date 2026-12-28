from supabase import Client

from app.repositories.leave_requests import LeaveRequestsRepository
from app.repositories.users import UsersRepository
from app.schemas.leave import LeaveRequestCreate
from app.services.organization_service import admin_level_count
from app.services.profile_service import SelfApprovalError, can_resolve


class LeaveNotFoundError(Exception):
    pass


class LeaveAlreadyResolvedError(Exception):
    pass


class LeaveService:
    """Reads through the caller's RLS-scoped client; writes through the
    service-role client, because the database gives nobody direct
    INSERT/UPDATE on `leave_requests` — the API sets the requester and the
    approver from the verified caller and enforces who may approve."""

    def __init__(self, user_client: Client, service_client: Client):
        self._leave = LeaveRequestsRepository(user_client)
        self._write = LeaveRequestsRepository(service_client)
        self._users = UsersRepository(user_client)

    def request_leave(self, org_id: str, user_id: str, payload: LeaveRequestCreate) -> dict:
        return self._write.create(
            org_id,
            user_id,
            payload.leave_type,
            payload.start_date.isoformat(),
            payload.end_date.isoformat(),
            payload.reason,
        )

    def list_leave_requests(self) -> list[dict]:
        return self._leave.list_all()

    def resolve(self, leave_id: str, admin_id: str, approve: bool) -> dict:
        leave = self._leave.get(leave_id)
        if leave is None:
            raise LeaveNotFoundError()
        if leave["status"] != "pending":
            raise LeaveAlreadyResolvedError()
        if not can_resolve(admin_id, leave["requested_by"], admin_level_count(self._users.list_for_org())):
            raise SelfApprovalError()
        resolved = self._write.mark_resolved(leave_id, admin_id, "approved" if approve else "rejected")
        if resolved is None:
            raise LeaveAlreadyResolvedError()
        return resolved
