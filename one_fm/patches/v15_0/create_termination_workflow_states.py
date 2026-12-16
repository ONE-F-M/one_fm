import frappe

# The Termination process (a Processa map imported by hand) writes these Workflow State
# values to Termination.workflow_state. A state that has no master cannot be used, and
# Workflow State.style is mandatory on this site, so every state is created with a style.
#
# A state that already exists is left exactly as it is: other workflows may share it
# and it must not be restyled from here.
WORKFLOW_STATES = {
	"Pending Legal Decision": "Danger",
	"Approved by Legal Manager": "Success",
	"Rejected by Legal Manager": "Danger",
}


def execute():
	for state, style in WORKFLOW_STATES.items():
		if frappe.db.exists("Workflow State", state):
			continue
		frappe.get_doc({
			"doctype": "Workflow State",
			"workflow_state_name": state,
			"style": style,
		}).insert(ignore_permissions=True)
