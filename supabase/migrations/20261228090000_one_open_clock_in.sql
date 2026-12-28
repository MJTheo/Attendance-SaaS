-- One open shift per person, enforced by the database.
--
-- The API checks "already clocked in?" and then inserts, which is not atomic:
-- two clock-in taps a few milliseconds apart both pass the check and both
-- insert. This index lets only one through; the API turns the resulting
-- unique violation (23505) into the usual 409 "Already clocked in".
--
-- Absent rows are excluded: the closeout job writes them with no clock_out
-- by design, and they are never an open shift.
--
-- If this fails with a duplicate-key error, someone already has two open
-- records. Find them with:
--   select user_id, count(*) from attendance_records
--   where clock_out is null and status <> 'absent' group by user_id having count(*) > 1;
-- and fix them through a correction before re-running.
create unique index attendance_records_one_open_per_user
on attendance_records (user_id)
where clock_out is null and status <> 'absent';
