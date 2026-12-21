// Ported from the BA site Client Script "Temporary Access Request-Form".
// The controller also sets the approver on save, for users who cannot read their manager's Employee record.

const MAX_VALID_DAYS = 30;

function get_valid_till_error(frm) {
	if (!frm.doc.valid_till) {
		return null;
	}
	const today = frappe.datetime.get_today();
	const latest = frappe.datetime.add_days(today, MAX_VALID_DAYS);
	if (frappe.datetime.get_diff(frm.doc.valid_till, today) < 0) {
		return __("Valid Till cannot be in the past.");
	}
	if (frappe.datetime.get_diff(frm.doc.valid_till, latest) > 0) {
		return __("Valid Till cannot be more than {0} days from today.", [MAX_VALID_DAYS]);
	}
	return null;
}

function set_default_valid_till(frm) {
	if (!frm.is_new() || frm.doc.valid_till) {
		return;
	}
	frm.set_value("valid_till", frappe.datetime.add_days(frappe.datetime.get_today(), MAX_VALID_DAYS));
}

function set_default_employee(frm) {
	if (!frm.is_new() || frm.doc.employee) {
		return;
	}
	frappe.db.get_value("Employee", { user_id: frappe.session.user }, "name").then((r) => {
		const employee = r.message && r.message.name;
		if (employee && !frm.doc.employee) {
			frm.set_value("employee", employee);
		}
	});
}

async function set_approver(frm) {
	if (!frm.doc.employee) {
		return;
	}
	try {
		const { message: employee } = await frappe.db.get_value("Employee", frm.doc.employee, ["user_id", "reports_to"]);
		if (!employee) {
			return;
		}
		if (employee.user_id) {
			const super_user_roles = await frappe.db.get_list("Has Role", {
				parent_doctype: "User",
				filters: { parent: employee.user_id, role: "Super User" },
				fields: ["name"],
				limit: 1,
			});
			if (super_user_roles.length) {
				await frm.set_value("approver", employee.user_id);
				return;
			}
		}
		if (employee.reports_to) {
			const { message: manager } = await frappe.db.get_value("Employee", employee.reports_to, "user_id");
			if (manager && manager.user_id) {
				await frm.set_value("approver", manager.user_id);
			}
		}
	} catch (error) {
		frappe.msgprint(__("Could not determine the approver: {0}", [error.message || error]));
	}
}

frappe.ui.form.on("Temporary Access Request", {
	refresh(frm) {
		// The saved date, so validate can tell whether the user changed it.
		frm.saved_valid_till = frm.doc.valid_till;
		frm.toggle_enable(["employee", "approver"], false);
		set_default_employee(frm);
		set_default_valid_till(frm);
	},

	employee(frm) {
		set_approver(frm);
	},

	valid_till(frm) {
		const error = get_valid_till_error(frm);
		if (error) {
			frappe.msgprint(error);
			frm.set_value("valid_till", "");
		}
	},

	validate(frm) {
		// Only a draft's date, and only when it is new or changed (the same rule as the server).
		// An unchanged date that has since passed must not block saving, for example the
		// approver adding a rejection note to an expired request.
		if (frm.doc.docstatus !== 0) {
			return;
		}
		if (!frm.is_new() && frm.doc.valid_till === frm.saved_valid_till) {
			return;
		}
		const error = get_valid_till_error(frm);
		if (error) {
			frm.set_value("valid_till", "");
			frappe.throw(error);
		}
	},
});
