frappe.ui.form.on('Asset Movement', {
    onload: function(frm) {
        frm.set_query('asset', 'assets', function(doc, cdt, cdn) {
            let row = locals[cdt][cdn];
            return {
                filters: {
                    'item_code': row.rfm_item_code,
                    'status': ["not in", ["Draft"]]
                }
            };
        });
    }
});
