// Ported from the BA site Client Script "Temporary Access Request-Form".
// The approver is set on the server when the document is saved (see set_approver in the controller),
// because an Employee usually cannot read their manager's Employee record from the browser.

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

frappe.ui.form.on("Temporary Access Request", {
	refresh(frm) {
		frm.toggle_enable(["employee", "approver"], false);
		set_default_employee(frm);
		set_default_valid_till(frm);
	},

	valid_till(frm) {
		const error = get_valid_till_error(frm);
		if (error) {
			frappe.msgprint(error);
			frm.set_value("valid_till", "");
		}
	},

	validate(frm) {
		// Only a draft's dates are checked; the approval step must never be blocked by this.
		if (frm.doc.docstatus !== 0) {
			return;
		}
		const error = get_valid_till_error(frm);
		if (error) {
			frm.set_value("valid_till", "");
			frappe.throw(error);
		}
	},
});
