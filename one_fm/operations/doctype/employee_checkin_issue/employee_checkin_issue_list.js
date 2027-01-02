// Copyright (c) 2027, ONE FM and contributors
// For license information, please see license.txt

frappe.listview_settings["Employee Checkin Issue"] = {
	add_fields: ["workflow_state"],
	get_indicator(doc) {
		const colours = { "Pending Approval": "orange", Approved: "green", Rejected: "red" };
		const state = doc.workflow_state;
		if (!state) {
			return;
		}
		return [__(state), colours[state] || "gray", `workflow_state,=,${state}`];
	},
};
