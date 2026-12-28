from datetime import datetime, timezone

from supabase import Client

from app.repositories.attendance import AttendanceRepository
from app.repositories.corrections import CorrectionsRepository
from app.repositories.users import UsersRepository
from app.services.organization_service import admin_level_count
from app.services.profile_service import SelfApprovalError, can_resolve


class AttendanceRecordNotFoundError(Exception):
    pass


class CorrectionNotFoundError(Exception):
    pass


class CorrectionAlreadyResolvedError(Exception):
    pass


class InvalidCorrectionError(Exception):
    pass


def _aware(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class CorrectionsService:
    """Reads go through the caller's RLS-scoped client. Writes (a new request,
    resolving one) go through the service-role client: the database gives
    nobody direct INSERT/UPDATE on `corrections`, so requested_by/approved_by
    always come from the verified caller, old_value is snapshotted here, and
    new_value has passed CorrectionFields before it can be applied to an
    attendance record."""

    def __init__(self, user_client: Client, service_client: Client):
        self._corrections = CorrectionsRepository(user_client)
        self._write = CorrectionsRepository(service_client)
        self._users = UsersRepository(user_client)
        self._user_attendance = AttendanceRepository(user_client)
        self._service_attendance = AttendanceRepository(service_client)

    def request_correction(
        self, org_id: str, user_id: str, attendance_record_id: str, reason: str, new_value: dict
    ) -> dict:
        record = self._user_attendance.get_by_id(attendance_record_id)
        if record is None:
            raise AttendanceRecordNotFoundError()

        after = {**record, **new_value}
        if after.get("clock_in") and after.get("clock_out") and _aware(after["clock_out"]) <= _aware(after["clock_in"]):
            raise InvalidCorrectionError()

        old_value = {field: record.get(field) for field in new_value}
        return self._write.create(org_id, attendance_record_id, user_id, reason, old_value, new_value)

    def list_corrections(self) -> list[dict]:
        return self._corrections.list_all()

    def resolve(self, correction_id: str, admin_id: str, approve: bool) -> dict:
        correction = self._corrections.get(correction_id)
        if correction is None:
            raise CorrectionNotFoundError()
        if correction["status"] != "pending":
            raise CorrectionAlreadyResolvedError()
        if not can_resolve(admin_id, correction["requested_by"], admin_level_count(self._users.list_for_org())):
            raise SelfApprovalError()

        # Resolve first: it only succeeds while the request is still pending,
        # so two admins racing can't both act on it (an approve and a reject
        # can't both win). Then apply.
        resolved = self._write.mark_resolved(correction_id, admin_id, "approved" if approve else "rejected")
        if resolved is None:
            raise CorrectionAlreadyResolvedError()
        if approve:
            self._service_attendance.apply_correction(correction["attendance_record_id"], correction["new_value"])
        return resolved
