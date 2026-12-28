-- Corrections and leave requests are written by the API only.
--
-- Apply only AFTER the backend that writes them with the service-role client
-- is deployed: until then the old backend writes them with the caller's own
-- client, which this migration stops being allowed to. (Same two-step order
-- as 20261106090100_attendance_writes_via_api.sql.)
--
-- Why: through PostgREST a staff member could insert a correction with any
-- new_value (the API applies it to the attendance record with the service
-- role when an admin approves) and any old_value (it is the audit trail), and
-- an admin could edit a pending request's contents or approved_by directly.
-- Self-approval is also checked only in the API. With the writes behind the
-- API, the new_value is validated, old_value is snapshotted server-side, and
-- requested_by/approved_by come from the verified caller. Reads are
-- unchanged: RLS still scopes every SELECT.
drop policy "staff can request a correction on their own attendance record" on corrections;
drop policy "admins can resolve pending corrections in their org" on corrections;
revoke insert, update on corrections from authenticated;

drop policy "staff can request leave for themselves" on leave_requests;
drop policy "admins can resolve pending leave requests in their org" on leave_requests;
revoke insert, update on leave_requests from authenticated;
