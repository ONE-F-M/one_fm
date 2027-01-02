frappe.listview_settings["Shift Permission"] = {
	add_fields: ["workflow_state"],
	get_indicator: function (doc) {
		const colours = {
			"Draft": "red",
			"Pending Approver": "orange",
			"Approved": "green",
			"Rejected": "gray",
			"Cancelled": "red",
		};
		if (doc.workflow_state) {
			return [__(doc.workflow_state), colours[doc.workflow_state] || "gray", "workflow_state,=," + doc.workflow_state];
		}
	},
};
