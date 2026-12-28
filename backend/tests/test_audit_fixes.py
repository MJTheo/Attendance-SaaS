"""Fixes from the repo audit: corrections and leave are written and approved
safely, a double-tap on Clock in can't open two shifts, long queries aren't
cut at 1000 rows, the signup access code can't be brute-forced, and the weekly
report counts late-and-left-early people as late."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pyotp
import pytest
from postgrest.exceptions import APIError

from app.jobs.reports import _summarize
from app.repositories.paging import fetch_all
from app.services import attendance_service, auth_service
from app.services.attendance_service import AlreadyClockedInError, AttendanceService
from app.services.auth_service import AuthService, InvalidAccessCodeError, TooManyAttemptsError
from app.services.corrections_service import (
    CorrectionAlreadyResolvedError,
    CorrectionsService,
    InvalidCorrectionError,
    SelfApprovalError,
)
from app.services.leave_service import LeaveAlreadyResolvedError, LeaveService
from app.services.leave_service import SelfApprovalError as LeaveSelfApprovalError

ADMIN_A = {"id": "admin-a", "role": "admin"}
ADMIN_B = {"id": "admin-b", "role": "admin"}
STAFF = {"id": "staff-1", "role": "staff"}


# ---------- corrections ----------

class FakeCorrections:
    def __init__(self, rows=(), lose_the_race=False):
        self.rows = {row["id"]: dict(row) for row in rows}
        self.lose_the_race, self.calls = lose_the_race, []

    def get(self, correction_id):
        return self.rows.get(correction_id)

    def create(self, *args):
        self.calls.append(("create", *args))
        return {"id": "new"}

    def mark_resolved(self, correction_id, approved_by, new_status):
        self.calls.append(("resolve", correction_id, approved_by, new_status))
        return None if self.lose_the_race else {"id": correction_id, "status": new_status}


class FakeAttendance:
    def __init__(self, record=None):
        self.record, self.applied = record, []

    def get_by_id(self, record_id):
        return self.record

    def apply_correction(self, record_id, fields):
        self.applied.append((record_id, fields))


class FakeUsers:
    def __init__(self, users):
        self.users = users

    def list_for_org(self):
        return self.users


def corrections_service(rows=(), users=(ADMIN_A, ADMIN_B, STAFF), record=None, lose_the_race=False):
    service = CorrectionsService(object(), object())
    service._corrections = FakeCorrections(rows)
    service._write = FakeCorrections(rows, lose_the_race)
    service._users = FakeUsers(list(users))
    service._user_attendance = FakeAttendance(record)
    service._service_attendance = FakeAttendance()
    return service


PENDING = {"id": "c1", "status": "pending", "requested_by": "staff-1", "attendance_record_id": "r1",
           "new_value": {"status": "late"}}
RECORD = {"id": "r1", "clock_in": "2026-11-02T01:00:00+00:00", "clock_out": "2026-11-02T09:00:00+00:00",
          "status": "present"}


def test_a_request_snapshots_old_value_on_the_server_and_is_written_with_the_write_client():
    service = corrections_service(record=RECORD)
    service.request_correction("org", "staff-1", "r1", "wrong status", {"status": "late"})
    assert service._write.calls == [("create", "org", "r1", "staff-1", "wrong status", {"status": "present"}, {"status": "late"})]
    assert service._corrections.calls == []


def test_a_clock_out_before_the_clock_in_is_refused():
    service = corrections_service(record=RECORD)
    with pytest.raises(InvalidCorrectionError):
        service.request_correction("org", "staff-1", "r1", "typo", {"clock_out": "2026-11-02T00:30:00+00:00"})
    assert service._write.calls == []


def test_approving_resolves_then_applies_the_new_value():
    service = corrections_service(rows=[PENDING])
    service.resolve("c1", "admin-a", approve=True)
    assert service._write.calls == [("resolve", "c1", "admin-a", "approved")]
    assert service._service_attendance.applied == [("r1", {"status": "late"})]


def test_rejecting_applies_nothing():
    service = corrections_service(rows=[PENDING])
    service.resolve("c1", "admin-a", approve=False)
    assert service._service_attendance.applied == []


def test_losing_the_race_to_another_admin_applies_nothing():
    service = corrections_service(rows=[PENDING], lose_the_race=True)
    with pytest.raises(CorrectionAlreadyResolvedError):
        service.resolve("c1", "admin-a", approve=True)
    assert service._service_attendance.applied == []


def test_an_admin_cannot_approve_their_own_correction_unless_they_are_the_only_admin():
    own = {**PENDING, "requested_by": "admin-a"}
    service = corrections_service(rows=[own])
    with pytest.raises(SelfApprovalError):
        service.resolve("c1", "admin-a", approve=True)
    assert service._service_attendance.applied == []
    corrections_service(rows=[own]).resolve("c1", "admin-b", approve=True)  # someone else may
    only_admin = corrections_service(rows=[own], users=[ADMIN_A, STAFF])
    only_admin.resolve("c1", "admin-a", approve=True)
    assert only_admin._service_attendance.applied == [("r1", {"status": "late"})]


# ---------- leave ----------

class FakeLeave:
    def __init__(self, row, lose_the_race=False):
        self.row, self.lose_the_race, self.resolved = row, lose_the_race, []

    def get(self, leave_id):
        return self.row

    def mark_resolved(self, leave_id, approved_by, new_status):
        self.resolved.append((leave_id, approved_by, new_status))
        return None if self.lose_the_race else {"id": leave_id, "status": new_status}


def leave_service(row, users=(ADMIN_A, ADMIN_B, STAFF), lose_the_race=False):
    service = LeaveService(object(), object())
    service._leave = FakeLeave(row)
    service._write = FakeLeave(row, lose_the_race)
    service._users = FakeUsers(list(users))
    return service


def test_an_admin_cannot_approve_their_own_leave_unless_they_are_the_only_admin():
    own = {"id": "l1", "status": "pending", "requested_by": "admin-a"}
    service = leave_service(own)
    with pytest.raises(LeaveSelfApprovalError):
        service.resolve("l1", "admin-a", approve=True)
    assert service._write.resolved == []
    assert leave_service(own).resolve("l1", "admin-b", approve=True)["status"] == "approved"
    assert leave_service(own, users=[ADMIN_A, STAFF]).resolve("l1", "admin-a", approve=True)["status"] == "approved"


def test_leave_resolved_by_someone_else_first_is_a_conflict():
    pending = {"id": "l1", "status": "pending", "requested_by": "staff-1"}
    with pytest.raises(LeaveAlreadyResolvedError):
        leave_service(pending, lose_the_race=True).resolve("l1", "admin-a", approve=True)


# ---------- clock-in race ----------

def test_the_second_of_two_simultaneous_clock_ins_is_a_conflict(frozen_now):
    frozen_now(attendance_service, datetime(2026, 11, 2, 1, 0, tzinfo=timezone.utc))

    class RacingRepo:
        def get_open_record(self, user_id): return None
        def list_for_user_range(self, user_id, start, end): return []
        def create_clock_in(self, org_id, user_id, clock_in_at, status):
            # The unique index "one open record per person" refuses the insert.
            raise APIError({"message": "duplicate key", "code": "23505", "hint": None, "details": None})

    with pytest.raises(AlreadyClockedInError):
        AttendanceService(RacingRepo()).clock_in("org", "user", ZoneInfo("Asia/Manila"))


# ---------- long queries ----------

class FakeQuery:
    def __init__(self, rows):
        self.rows, self.bounds = rows, None

    def range(self, start, end):
        self.bounds = (start, end)
        return self

    def execute(self):
        start, end = self.bounds
        return type("Response", (), {"data": self.rows[start:end + 1]})()


def test_fetch_all_reads_past_the_per_call_row_cap():
    rows = [{"n": i} for i in range(2500)]
    assert fetch_all(lambda: FakeQuery(rows)) == rows


def test_fetch_all_stops_at_the_limit():
    rows = [{"n": i} for i in range(2500)]
    assert fetch_all(lambda: FakeQuery(rows), limit=1500) == rows[:1500]


# ---------- signup access code ----------

SECRET = "JBSWY3DPEHPK3PXP"


@pytest.fixture
def fresh_budget():
    auth_service._wrong_code_times.clear()
    yield
    auth_service._wrong_code_times.clear()


def _wrong_code():
    totp = pyotp.TOTP(SECRET)
    return next(code for code in ("000000", "111111", "222222") if not totp.verify(code, valid_window=6))


def test_wrong_access_codes_run_out_of_budget_even_for_the_right_code(fresh_budget):
    service = AuthService(object(), SECRET)
    for _ in range(auth_service.MAX_WRONG_CODES_PER_HOUR):
        with pytest.raises(InvalidAccessCodeError):
            service.signup_organization("u", "u@example.com", "Org", "Name", _wrong_code())
    with pytest.raises(TooManyAttemptsError):
        service.signup_organization("u", "u@example.com", "Org", "Name", pyotp.TOTP(SECRET).now())


# ---------- weekly report ----------

def test_a_person_late_and_leaving_early_counts_as_late_in_the_report():
    records = [
        {"user_id": "ana", "status": "late_early_leave", "users": {"name": "Ana"}},
        {"user_id": "ana", "status": "present", "users": {"name": "Ana"}},
    ]
    report = _summarize(records, datetime(2026, 11, 2, tzinfo=timezone.utc), datetime(2026, 11, 9, tzinfo=timezone.utc))
    assert report["users"][0]["late_rate"] == 0.5


# ---------- free-text limits ----------

def test_free_text_fields_have_a_length_limit():
    from pydantic import ValidationError

    from app.schemas.corrections import CorrectionRequest
    from app.schemas.leave import LeaveRequestCreate

    with pytest.raises(ValidationError):
        CorrectionRequest(attendance_record_id="r1", reason="x" * 1001, new_value={"status": "late"})
    with pytest.raises(ValidationError):
        LeaveRequestCreate(leave_type="sick", start_date="2026-11-02", end_date="2026-11-02", reason="x" * 1001)
    CorrectionRequest(attendance_record_id="r1", reason="x" * 1000, new_value={"status": "late"})
