import frappe

from one_fm.overrides.hd_ticket import has_cid_images, replace_cid_images


def execute():
	"""WI-005259: tickets created from an email kept the mail's <img src="cid:...">
	links in their description, so pasted pictures are broken on the edit ticket
	page. Point them at the files Frappe saved from the opening email.
	"""
	tickets = frappe.get_all(
		"HD Ticket",
		filters={"description": ["like", "%cid:%"]},
		fields=["name", "description"],
	)

	repaired = 0
	for ticket in tickets:
		if not has_cid_images(ticket.description):
			continue

		content = frappe.db.get_value(
			"Communication",
			{
				"reference_doctype": "HD Ticket",
				"reference_name": ticket.name,
				"sent_or_received": "Received",
			},
			"content",
			order_by="creation asc",
		)
		description = replace_cid_images(ticket.description, content)
		if description != ticket.description:
			frappe.db.set_value(
				"HD Ticket", ticket.name, "description", description, update_modified=False
			)
			repaired += 1

	print(f"Repaired inline images on {repaired} of {len(tickets)} HD Ticket(s)")
