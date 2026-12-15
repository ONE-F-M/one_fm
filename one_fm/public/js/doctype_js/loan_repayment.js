frappe.ui.form.on("Loan Repayment", {
	onload(frm) {
		if (frm.is_new()) {
			frm.set_value("custom_source", "Manual");
		}
	},
});
