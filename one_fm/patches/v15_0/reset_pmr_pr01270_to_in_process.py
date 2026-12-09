import frappe

PMR = "Project Manpower Request"
NAME = "PR01270"
WRONG_EMPLOYEES = ("HR-EMP-04670", "HR-EMP-04671")


def execute():
	"""Reopen PR01270 (HD-1958022): unlink two employees and move it from
	Completed back to In Process with 2 to hire.

	HR-EMP-04670 and HR-EMP-04671 were already linked to PR01231 (The Arena,
	Completed 2026-11-29) when they were linked again here on 2026-12-02,
	which completed this PMR. Nothing validated that an employee can close
	only one PMR. Neither employee is deployed at United Family Company.

	"Completed" is the only doc_status 1 state in the workflow, so docstatus 0 +
	In Process is a valid combination the workflow can drive forward again.
	Child rows of every table are reset to docstatus 0 because Frappe refuses
	to save a draft parent whose child rows are still submitted.

	Only the two named employees are unlinked; any other linked employee is
	kept and counted. A second run is a no-op because the PMR is no longer
	docstatus 1 + Completed.
	"""
	pmr = frappe.db.get_value(
		PMR, {"name": NAME, "docstatus": 1, "workflow_state": "Completed"},
		["name", "count", "historically_joined_qty", "erf", "qty_added_to_erf"],
		as_dict=True,
	)
	if not pmr:
		return

	for employee in WRONG_EMPLOYEES:
		frappe.db.delete(
			"PMR Fulfilled Employee",
			{"parent": NAME, "parenttype": PMR, "employee": employee},
		)

	# Same arithmetic as ProjectManpowerRequest.calculate_remaining_qty()
	fulfilled = sum(
		(row.qty or 0)
		for row in frappe.get_all(
			"PMR Fulfillment Action",
			filters={"parent": NAME, "parenttype": PMR},
			fields=["qty"],
		)
	)
	remaining_qty = max(0, (pmr.count or 0) - fulfilled)
	still_linked = frappe.db.count("PMR Fulfilled Employee", {"parent": NAME, "parenttype": PMR})
	number_to_hire = max(0, remaining_qty - still_linked - (pmr.historically_joined_qty or 0))

	frappe.db.set_value(
		PMR, NAME,
		{
			"docstatus": 0,
			"workflow_state": "In Process",
			"remaining_qty": remaining_qty,
			"number_to_hire": number_to_hire,
		},
		update_modified=False,
	)

	for df in frappe.get_meta(PMR).get_table_fields():
		frappe.db.set_value(
			df.options, {"parent": NAME, "parenttype": PMR}, "docstatus", 0, update_modified=False
		)

	# In Process is an active state: the PMR should contribute number_to_hire
	# to the ERF, as update_erf_headcount() would. Completed left it at 0.
	delta = number_to_hire - (pmr.qty_added_to_erf or 0)
	if pmr.erf and delta:
		required = frappe.db.get_value("ERF", pmr.erf, "number_of_candidates_required") or 0
		frappe.db.set_value("ERF", pmr.erf, "number_of_candidates_required", required + delta)
		frappe.db.set_value(PMR, NAME, "qty_added_to_erf", number_to_hire, update_modified=False)

	frappe.get_doc({
		"doctype": "Comment",
		"comment_type": "Info",
		"reference_doctype": PMR,
		"reference_name": NAME,
		"content": "Reopened to In Process (HD-1958022): unlinked HR-EMP-04670 and "
			"HR-EMP-04671, who were already linked to PR01231.",
	}).insert(ignore_permissions=True)
