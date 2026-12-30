// Copyright (c) 2025, ONE FM and contributors
// For license information, please see license.txt

frappe.ui.form.on("Leave Handover", {
	after_save(frm) {
		frm.dashboard.clear_headline();
		if (frm.doc.handover_items && frm.doc.handover_items.length > 0) {
			const doctype_counts = frm.doc.handover_items.reduce((acc, item) => {
				acc[item.reference_doctype] = (acc[item.reference_doctype] || 0) + 1;
				return acc;
			}, {});

			const message_parts = Object.entries(doctype_counts).map(([doctype, count]) => {
				return `${count} ${doctype}`;
			});

			const message = __("Found {0}. Proceed to set the relievers", [message_parts.join(", ")]);
			frappe.show_alert({ message: message, indicator: "green" });
		}
	}
});
