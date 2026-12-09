import frappe

from one_fm.overrides.leave_application import repair_missing_leave_attendance

# Leaves approved before the synchronous Attendance fix could have lost their background job.
TO_DATE_FROM = "2026-11-01"


def execute():
    """Create the Attendance that approved leaves ending on/after 2026-11-01 are missing.

    Safe to re-run: only dates without a live Attendance get a row, and leaves that
    are already fully marked are not picked up.
    """
    frappe.flags.in_patch = True
    summary = repair_missing_leave_attendance(to_date_from=TO_DATE_FROM)
    repaired = summary.get("repaired", [])
    failed = summary.get("failed", [])
    print(f"Repaired attendance for {len(repaired)} leave(s): {', '.join(repaired)}")
    print(f"Failed for {len(failed)} leave(s): {', '.join(failed)}")
