// The Attendance Request Workflow is inactive (Processa sets workflow_state), so Frappe
// no longer renders the state itself.
const ATTENDANCE_REQUEST_STATE_COLOURS = {
	"Draft": "red",
	"Pending Approval": "orange",
	"Approved": "green",
	"Rejected": "red",
	"Cancelled": "gray",
};

frappe.listview_settings["Attendance Request"] = {
	add_fields: ["workflow_state"],

	get_indicator(doc) {
		if (doc.workflow_state) {
			return [
				__(doc.workflow_state),
				ATTENDANCE_REQUEST_STATE_COLOURS[doc.workflow_state] || "gray",
				"workflow_state,=," + doc.workflow_state,
			];
		}
	},
};
