// The Contracts Workflow is retired (Processa sets workflow_state), so Frappe no longer renders the
// state itself. Colours mirror the Workflow State styles.
const CONTRACT_STATE_COLOURS = {
	"Draft": "red",
	"Submit to Legal Manager": "blue",
	"Submit to Finance Manager": "blue",
	"Submit to Operations Admin": "blue",
	"Active": "blue",
	"Inactive": "gray",
};

frappe.listview_settings["Contracts"] = {
	add_fields: ["workflow_state"],

	get_indicator(doc) {
		if (doc.workflow_state) {
			return [
				__(doc.workflow_state),
				CONTRACT_STATE_COLOURS[doc.workflow_state] || "gray",
				"workflow_state,=," + doc.workflow_state,
			];
		}
	},
};
