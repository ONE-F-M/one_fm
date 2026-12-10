import frappe
# Injected JS that overrides the Warehouse filter's get_data in the Stock Balance report
# to allow Group Warehouses (is_group=1) to appear in the MultiSelectList dropdown.
# This is appended to the standard Stock Balance JS via the override_whitelisted_methods hook
# registered in hooks.py, which is the correct Frappe-native way to override a whitelisted API.
_STOCK_BALANCE_JS_PATCH = """
frappe.after_ajax(function() {
	if (!frappe.query_reports["Stock Balance"]) return;
	var warehouseFilter = frappe.query_reports["Stock Balance"].filters.find(
		function(f) { return f.fieldname === "warehouse"; }
	);
	if (!warehouseFilter) return;
	warehouseFilter.get_data = function(txt) {
		var warehouse_type = frappe.query_report.get_filter_value("warehouse_type");
		var company = frappe.query_report.get_filter_value("company");
		var filters = {};
		if (warehouse_type) filters.warehouse_type = warehouse_type;
		if (company) filters.company = company;
		return frappe.db.get_link_options("Warehouse", txt, filters);
	};
});
"""
@frappe.whitelist()
def custom_get_script(report_name: str) -> dict:
	"""
	Override for frappe.desk.query_report.get_script.
	Registered via override_whitelisted_methods in hooks.py.
	Appends custom JS to the Stock Balance report script to allow Group Warehouses
	to appear in the Warehouse filter dropdown.
	"""
	from frappe.desk.query_report import get_script as _original_get_script
	res = _original_get_script(report_name)
	if report_name == "Stock Balance":
		res["script"] = (res.get("script") or "") + _STOCK_BALANCE_JS_PATCH
	return res