# Gate for a cancellation request. Sets result["step_valid"]; on False the process stops the request
# and tells the requester what to fix. Checks the requester's roles, not the session user.
requester = task_data.get("requester") or doc.modified_by
errors = []

# A linked Accommodation Leave Movement (IN or OUT) that is not cancelled keeps the leave locked.
if frappe.db.exists("Accommodation Leave Movement", {"leave_application": doc.name, "docstatus": ["!=", 2]}):
	errors.append(
		frappe._(
			"There are Accommodation Leave Movement records linked to this leave that are not cancelled. "
			"Please cancel the movement records first."
		)
	)

# A paid leave can only be cancelled by a System Manager.
if (
	(doc.workflow_state == "Approved" or doc.status == "Approved")
	and doc.custom_is_paid
	and "System Manager" not in frappe.get_roles(requester)
):
	errors.append(
		frappe._("This leave application has been paid and cannot be canceled. Please contact the Administrator.")
	)

# The reason must be more than 10 characters.
if len((doc.custom_reason_for_cancel or "").strip()) <= 10:
	errors.append(frappe._("The reason for cancellation must be more than 10 characters."))

result["step_valid"] = not errors
if errors:
	frappe.msgprint(
		"<br>".join(errors),
		title=frappe._("Cannot Cancel Leave Application"),
		indicator="red",
	)
