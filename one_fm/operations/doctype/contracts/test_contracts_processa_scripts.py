# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Contracts process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase


SCRIPTS = {
	"Generate Due Contract Invoices": """# Contract billing. Two things live here: the rules that build a contract's Sales Invoice(s), and
# the daily run that decides which contracts are due.
# generate_sales_invoice(contract, month, year, attendance_based_on) is the billing rule that used to
# be Contracts.generate_sales_invoice. The Generate Sales Invoice button on the contract and the daily
# run both reach it. get_contract_invoice_items is the Sales Invoice "Get Items From > Contracts" rule.
# The two are kept apart on purpose: their quantity logic is not the same.
#
# The daily run starts at the map's timer. The timer sweep stops after 5 minutes, so the map pass only
# queues this same script on the long queue; the queued pass has in_background set and bills.
# For every Active contract whose Invoice Submission
# Due Date is today (or End of Month on the month's last day), generates the Sales Invoice(s) for the
# Invoice Submission Month: the current month, or the previous month when the contract says so.
# Invoice Frequency, as the old 03:12 job read it: Monthly (or blank) bills on every due date.
# Quarterly bills only when the full months since the contract Start Date, plus one, divide by 3,
# and then bills the three months up to the Invoice Submission Month. Yearly is not billed here.
# A contract is skipped when it already has a Sales Invoice that is not cancelled for the period:
# one whose From Date falls in it, or one with no From Date posted this month (the Generate Sales
# Invoice button and this job set no From Date). A contract that fails is logged and the rest run.
MONTH_MAP = {
	"January": 1, "February": 2, "March": 3, "April": 4,
	"May": 5, "June": 6, "July": 7, "August": 8,
	"September": 9, "October": 10, "November": 11, "December": 12,
}


def get_post_schedules_for_item(item_code, project, start_date, end_date):
	# Get post schedules for a given item code, project, and date range.
	operation_roles = frappe.db.get_list(
		"Operations Role",
		filters={
			"sale_item": item_code,
			"status": "Active",
			"project": project
		},
		pluck="name"
	)

	if not operation_roles:
		return []

	# Get operation post names only
	operation_post_names = frappe.db.get_list(
		"Operations Post",
		filters={
			"project": project,
			"post_template": ["in", operation_roles],
			"status": "Active"
		},
		pluck="name"
	)

	if not operation_post_names:
		return []

	# Get post schedules for the posts in the date range
	return frappe.db.get_list(
		"Post Schedule",
		filters={
			"date": ["between", [start_date, end_date]],
			"project": project,
			"post": ["in", operation_post_names],
			"post_status": "Planned"
		},
		fields=["name", "project", "site"]
	)


def get_post_name_for_item(item_code, project):
	# A human-readable post identifier for error messages: the first active Operations Post
	# linked to this item's Operations Role.
	operation_roles = frappe.db.get_list(
		"Operations Role",
		filters={"sale_item": item_code, "status": "Active", "project": project},
		pluck="name"
	)
	if not operation_roles:
		return item_code

	post_name = frappe.db.get_value(
		"Operations Post",
		filters={"project": project, "post_template": ["in", operation_roles], "status": "Active"},
		fieldname="name"
	)
	return post_name or item_code


def get_billable_quantity_for_item(item_code, rate_type, count, post_schedules, project, start_date, end_date, group_by_site=False, attendance_based_on="Attendance Status"):
	# The billable quantity for an item and date range: a number by default, or a dict of site to
	# quantity when group_by_site is set. 0 (or {}) when there are no post schedules or sites.
	if not post_schedules:
		return {} if group_by_site else 0

	site_names = list(set([
		post_schedule.get("site")
		for post_schedule in post_schedules
		if post_schedule.get("site")
	]))

	if not site_names:
		return {} if group_by_site else 0

	# Convert start_date to "October" and "2025" format
	month, year = start_date.strftime("%B %Y").split(" ")
	is_hourly = rate_type == "Hourly"

	site_quantities = {}

	for site in site_names:
		site_quantity = 0
		existing_attendance_amendment = frappe.db.get_all("Attendance Approval", {"month": month, "year": year, "project": project, "site": site, "attendance_based_on": attendance_based_on, "workflow_state": "Approved"}, pluck="name")

		if existing_attendance_amendment:
			# Case: Approved Attendance Amendment exists - fetch EXCLUSIVELY from Amendment
			start_day = start_date.day
			end_day = end_date.day
			days_in_range = list(range(start_day, end_day + 1))

			day_fields = [f"day_{i}_hour" for i in range(1, end_day + 1)] if is_hourly else [f"day_{i}" for i in range(1, end_day + 1)]

			basic_attendance_records = frappe.db.get_all(
				"Attendance Approval Item",
				filters={
					"parent": ["IN", existing_attendance_amendment],
					"sale_item": item_code,
				},
				fields=day_fields
			)

			overtime_attendance_records = frappe.db.get_all(
				"Attendance Approval OT Item",
				filters={
					"parent": ["IN", existing_attendance_amendment],
					"sale_item": item_code,
				},
				fields=day_fields
			)

			if is_hourly:
				billable_basic_hours = sum(
					frappe.utils.flt(record.get(f"day_{day}_hour") or 0)
					for record in basic_attendance_records
					for day in days_in_range
				)

				billable_overtime_hours = sum(
					frappe.utils.flt(record.get(f"day_{day}_hour") or 0)
					for record in overtime_attendance_records
					for day in days_in_range
				)

				site_quantity += frappe.utils.flt(billable_basic_hours + billable_overtime_hours)

			else:
				billable_basic_days = sum(
					1
					for record in basic_attendance_records
					for day in days_in_range
					if record.get(f"day_{day}") == "Present"
				)

				billable_overtime_days = sum(
					1
					for record in overtime_attendance_records
					for day in days_in_range
					if record.get(f"day_{day}") == "Present"
				)

				site_quantity += billable_basic_days + billable_overtime_days

		else:
			# Case: No Approved Attendance Amendment - query all Operation Posts to sum from Attendance doctype
			# Verify active Operation Posts exist for this site/item
			operation_roles = frappe.db.get_list(
				"Operations Role",
				filters={"sale_item": item_code, "status": "Active", "project": project},
				pluck="name"
			)

			active_posts = frappe.db.count(
				"Operations Post",
				filters={
					"project": project,
					"site": site,
					"post_template": ["in", operation_roles],
					"status": "Active"
				}
			)

			if active_posts > 0:
				attendance_filters = {
					"attendance_date": ["between", [start_date, end_date]],
					"project": project,
					"site": site,
					"sale_item": item_code,
					"status": "Present",
					"docstatus": 1
				}

				if is_hourly:
					hourly_attendance = frappe.get_list(
						"Attendance",
						filters=attendance_filters,
						fields=["working_hours", "operations_shift"]
					)

					if attendance_based_on == "Shift Hours":
						# Fetch duration from Operations Shift for each attendance record
						ops_shift_names = list({att.operations_shift for att in hourly_attendance if att.operations_shift})
						shift_duration_cache = {}
						if ops_shift_names:
							ops_shifts = frappe.get_all("Operations Shift",
								filters={"name": ["in", ops_shift_names]},
								fields=["name", "duration"]
							)
							shift_duration_cache = {s.name: frappe.utils.flt(s.duration) for s in ops_shifts}
						site_quantity += sum(shift_duration_cache.get(att.operations_shift, 0) for att in hourly_attendance)
					else:
						# Working Hours - use actual working hours from Attendance
						site_quantity += sum(frappe.utils.flt(att.get("working_hours") or 0) for att in hourly_attendance)
				else:
					site_quantity += frappe.db.count("Attendance", attendance_filters)

		# For Monthly rate type: Required Days = count of Planned Post Schedule rows for this site.
		# The attendance-based site_quantity is only used for Daily/Hourly.
		if rate_type == "Monthly":
			site_quantity = len([ps for ps in post_schedules if ps.get("site") == site])

		site_quantities[site] = site_quantity

	if group_by_site:
		return site_quantities

	return sum(site_quantities.values())


def generate_sales_invoice(contract, month, year, attendance_based_on="Attendance Status"):
	# Generate a Sales Invoice for the contract (a Contracts document) for a month and year. Returns
	# the created Sales Invoice, or a list of them when the contract bills one invoice per item or
	# per site. Throws when there is nothing to bill.
	try:
		# Create date string for the first day of selected month/year
		month = frappe.utils.cint(month)
		year = frappe.utils.cint(year)
		selected_period_start_date = frappe.utils.getdate(f"{year}-{month:02d}-01")
		selected_period_end_date = frappe.utils.get_last_day(selected_period_start_date)

		mode = contract.create_sales_invoice_as or "Single Invoice"

		if mode == "Single Invoice":
			sales_invoice_doc = frappe.new_doc("Sales Invoice")
			sales_invoice_doc.customer = contract.client
			sales_invoice_doc.due_date = frappe.utils.add_to_date(frappe.utils.getdate(), days=1)
			sales_invoice_doc.project = contract.project
			sales_invoice_doc.contracts = contract.name
			sales_invoice_doc.currency = contract.currency_ or "KWD"

			if contract.price_list:
				pl_currency = frappe.db.get_value("Price List", contract.price_list, "currency")
				if pl_currency and pl_currency != sales_invoice_doc.currency:
					frappe.msgprint(
						frappe._("Warning: Contract currency ({0}) does not match Price List currency ({1}). Please verify exchange rates.")
						.format(sales_invoice_doc.currency, pl_currency),
						indicator="orange",
						alert=True
					)

			for item in contract.items:
				if item.item_type == "Service":
					post_schedules = get_post_schedules_for_item(item.item_code, contract.project, selected_period_start_date, selected_period_end_date)

					if item.rate_type == "Monthly" and len(post_schedules) == 0:
						post_name = get_post_name_for_item(item.item_code, contract.project)
						frappe.throw(frappe._(f"Post Schedule missing for {post_name}"))

					quantity = get_billable_quantity_for_item(item.item_code, item.rate_type, item.count, post_schedules, contract.project,
															   selected_period_start_date, selected_period_end_date, attendance_based_on=attendance_based_on)

					if item.rate_type == "Monthly" and quantity > item.count:
						frappe.msgprint(
							frappe._(f"Warning: Calculated Qty ({quantity}) exceeds the Contract Item Count ({item.count}) for {item.item_code}."),
							indicator="orange",
							alert=True
						)
						frappe.throw(
							frappe._(f"Cannot create Sales Invoice: Calculated Qty ({quantity}) for '{item.item_code}' exceeds the contracted count of {item.count}."),
							title=frappe._("Invoice Quantity Exceeded")
						)

					if post_schedules:
						sales_invoice_doc.append("items", {
							"item_code": item.item_code,
							"item_name": item.item_code,
							"description": item.item_name or item.item_code or "",
							"qty": quantity,
							"uom": item.uom,
							"rate": item.rate,
							"amount": quantity * item.rate,
							"custom_contract": contract.name,
							"custom_contract_item": item.name,
						})

				elif item.item_type == "Items":
					item_rate = frappe.utils.flt(item.amount) if item.is_fixed_fee else frappe.utils.flt(item.rate)
					sales_invoice_doc.append("items", {
						"item_code": item.item_code,
						"item_name": item.item_code,
						"description": item.item_name or item.item_code or "",
						"qty": 1,
						"uom": item.uom,
						"rate": item_rate,
						"amount": item_rate,
						"custom_contract": contract.name,
						"custom_contract_item": item.name,
					})

			if not sales_invoice_doc.items:
				frappe.throw("No billable items found for the selected period.")

			sales_invoice_doc.insert()

			return sales_invoice_doc

		elif mode == "Separate Item Line for Each Site":
			invoices_created = []

			for item in contract.items:
				if item.item_type == "Service":
					post_schedules = get_post_schedules_for_item(item.item_code, contract.project, selected_period_start_date, selected_period_end_date)

					if item.rate_type == "Monthly" and len(post_schedules) == 0:
						post_name = get_post_name_for_item(item.item_code, contract.project)
						frappe.throw(frappe._(f"Post Schedule missing for {post_name}"))

					quantity = get_billable_quantity_for_item(item.item_code, item.rate_type, item.count, post_schedules, contract.project,
															   selected_period_start_date, selected_period_end_date, attendance_based_on=attendance_based_on)

					if item.rate_type == "Monthly" and quantity > item.count:
						frappe.msgprint(
							frappe._(f"Warning: Calculated Qty ({quantity}) exceeds the Contract Item Count ({item.count}) for {item.item_code}."),
							indicator="orange",
							alert=True
						)
						frappe.throw(
							frappe._(f"Cannot create Sales Invoice: Calculated Qty ({quantity}) for '{item.item_code}' exceeds the contracted count of {item.count}."),
							title=frappe._("Invoice Quantity Exceeded")
						)

					if post_schedules and quantity > 0:
						sales_invoice_doc = frappe.new_doc("Sales Invoice")
						sales_invoice_doc.customer = contract.client
						sales_invoice_doc.due_date = frappe.utils.add_to_date(frappe.utils.getdate(), days=1)
						sales_invoice_doc.project = contract.project
						sales_invoice_doc.contracts = contract.name

						sales_invoice_doc.append("items", {
							"item_code": item.item_code,
							"item_name": item.item_code,
							"description": item.item_name or item.item_code or "",
							"qty": quantity,
							"uom": item.uom,
							"rate": item.rate,
							"amount": quantity * item.rate,
							"custom_contract": contract.name,
							"custom_contract_item": item.name,
						})

						if sales_invoice_doc.items:
							sales_invoice_doc.insert()
							invoices_created.append(sales_invoice_doc)

				elif item.item_type == "Items":
					item_rate = frappe.utils.flt(item.amount) if item.is_fixed_fee else frappe.utils.flt(item.rate)
					sales_invoice_doc = frappe.new_doc("Sales Invoice")
					sales_invoice_doc.customer = contract.client
					sales_invoice_doc.due_date = frappe.utils.add_to_date(frappe.utils.getdate(), days=1)
					sales_invoice_doc.project = contract.project
					sales_invoice_doc.contracts = contract.name

					sales_invoice_doc.append("items", {
						"item_code": item.item_code,
						"item_name": item.item_code,
						"description": item.item_name or item.item_code or "",
						"qty": 1,
						"uom": item.uom,
						"rate": item_rate,
						"amount": item_rate,
						"custom_contract": contract.name,
						"custom_contract_item": item.name,
					})

					sales_invoice_doc.insert()
					invoices_created.append(sales_invoice_doc)

			if not invoices_created:
				frappe.throw("No billable items found for the selected period.")

			return invoices_created[0] if len(invoices_created) == 1 else invoices_created

		elif mode == "Separate Invoice for Each Site":
			site_invoices_data = {}
			# Collect item-type rows outside of site grouping (they get added to every invoice)
			flat_item_rows = []

			for item in contract.items:
				if item.item_type == "Service":
					post_schedules = get_post_schedules_for_item(item.item_code, contract.project, selected_period_start_date, selected_period_end_date)

					if item.rate_type == "Monthly" and len(post_schedules) == 0:
						post_name = get_post_name_for_item(item.item_code, contract.project)
						frappe.throw(frappe._(f"Post Schedule missing for {post_name}"))

					site_quantities = get_billable_quantity_for_item(item.item_code, item.rate_type, item.count, post_schedules, contract.project,
															   selected_period_start_date, selected_period_end_date, group_by_site=True, attendance_based_on=attendance_based_on)

					if item.rate_type == "Monthly" and sum(site_quantities.values()) > item.count:
						frappe.throw(
							frappe._("Total billed quantity across all sites for {0} cannot exceed the contract count of {1}.").format(
								item.item_code, item.count
							)
						)
					for site, quantity in site_quantities.items():
						if quantity > 0:
							if site not in site_invoices_data:
								site_invoices_data[site] = []

							site_invoices_data[site].append({
								"item_code": item.item_code,
								"item_name": item.item_code,
								"description": item.item_name or item.item_code or "",
								"qty": quantity,
								"uom": item.uom,
								"rate": item.rate,
								"amount": quantity * item.rate,
								"custom_contract": contract.name,
								"custom_contract_item": item.name,
							})

				elif item.item_type == "Items":
					item_rate = frappe.utils.flt(item.amount) if item.is_fixed_fee else frappe.utils.flt(item.rate)
					flat_item_rows.append({
						"item_code": item.item_code,
						"item_name": item.item_code,
						"description": item.item_name or item.item_code or "",
						"qty": 1,
						"uom": item.uom,
						"rate": item_rate,
						"amount": item_rate,
						"custom_contract": contract.name,
						"custom_contract_item": item.name,
					})

			invoices_created = []

			for site, invoice_items in site_invoices_data.items():
				combined_items = invoice_items + flat_item_rows
				if combined_items:
					# Validate the Customer and Project linked to those sites match the Contract
					project_for_site = frappe.db.get_value("Operations Site", site, "project")
					if project_for_site != contract.project:
						frappe.throw(f"Project for Site {site} does not match Contract Project")

					customer_for_project = frappe.db.get_value("Project", project_for_site, "customer")
					if customer_for_project != contract.client:
						frappe.throw(f"Customer for Project linked to Site {site} does not match Contract Client")

					sales_invoice_doc = frappe.new_doc("Sales Invoice")
					sales_invoice_doc.customer = contract.client
					sales_invoice_doc.due_date = frappe.utils.add_to_date(frappe.utils.getdate(), days=1)
					sales_invoice_doc.project = contract.project
					sales_invoice_doc.contracts = contract.name

					for ext_item in combined_items:
						sales_invoice_doc.append("items", ext_item)

					if sales_invoice_doc.items:
						sales_invoice_doc.insert()
						invoices_created.append(sales_invoice_doc)

			# If there were only flat_item_rows (no service items with sites), create a single invoice
			if not site_invoices_data and flat_item_rows:
				sales_invoice_doc = frappe.new_doc("Sales Invoice")
				sales_invoice_doc.customer = contract.client
				sales_invoice_doc.due_date = frappe.utils.add_to_date(frappe.utils.getdate(), days=1)
				sales_invoice_doc.project = contract.project
				sales_invoice_doc.contracts = contract.name

				for ext_item in flat_item_rows:
					sales_invoice_doc.append("items", ext_item)

				sales_invoice_doc.insert()
				invoices_created.append(sales_invoice_doc)

			if not invoices_created:
				frappe.throw("No billable items found for the selected period.")

			return invoices_created[0] if len(invoices_created) == 1 else invoices_created

	except Exception as error:
		frappe.throw(frappe._(str(error)))


def get_contract_invoice_items(contract, month, year, attendance_based_on="Attendance Status"):
	# The rule behind Sales Invoice "Get Items From > Contracts". Returns
	# {"items": [...], "project": "...", "site": "...", "currency": "..."}.
	# Its quantity logic is its own and is not shared with generate_sales_invoice.
	contract_doc = frappe.get_doc("Contracts", contract)

	month_num = MONTH_MAP.get(month)
	if not month_num:
		frappe.throw(frappe._("Invalid month selected"))

	start_date = frappe.utils.getdate(f"{year}-{month_num:02d}-01")
	end_date = frappe.utils.get_last_day(start_date)

	# 1. Check for Approved Attendance Amendment matching the selected basis
	amendments = frappe.get_all("Attendance Approval", filters={
		"contract": contract,
		"month": month,
		"year": year,
		"attendance_based_on": attendance_based_on,
		"workflow_state": "Approved"
	}, pluck="name")

	# sale_item -> site -> { actual_days, total_hours }
	item_data = {}

	if amendments:
		amend_doc = frappe.get_doc("Attendance Approval", amendments[0])

		emp_names = list({row.employee for row in (amend_doc.get("attendance_details", []) + amend_doc.get("overtime_details", [])) if row.employee})
		employee_sites = {}
		if emp_names:
			rows = frappe.get_all("Employee", filters={"name": ["in", emp_names]}, fields=["name", "site"])
			employee_sites = {r.name: r.site for r in rows}

		is_hourly = attendance_based_on in ("Shift Hours", "Working Hours")

		def _accumulate(rows, use_hours=False):
			for row in rows:
				if not row.sale_item: continue
				site = getattr(row, "site", None) or employee_sites.get(row.employee) or amend_doc.site or ""
				item_data.setdefault(row.sale_item, {}).setdefault(site, {"actual_days": 0.0, "total_hours": 0.0})
				item_data[row.sale_item][site]["actual_days"] += frappe.utils.flt(row.working_days)
				if use_hours:
					total_hrs = sum(frappe.utils.flt(row.get(f"day_{i}_hour")) for i in range(1, 32))
					item_data[row.sale_item][site]["total_hours"] += total_hrs

		_accumulate(amend_doc.get("attendance_details", []), use_hours=is_hourly)
		_accumulate(amend_doc.get("overtime_details", []), use_hours=True)

	else:
		# Fallback to Frappe HR Attendance - query directly using sale_item on Attendance
		c_items = [i for i in contract_doc.get("items") if i.item_type == "Service"]
		sale_items = [i.item_code for i in c_items]

		if sale_items:
			attendances = frappe.get_all("Attendance", filters={
				"attendance_date": ["between", [start_date, end_date]],
				"project": contract_doc.project,
				"sale_item": ["in", sale_items],
				"status": "Present",
				"docstatus": 1
			}, fields=["sale_item", "site", "working_hours", "operations_shift"])

			# Build set of valid sites per sale_item from Post Schedules
			valid_sites_per_item = {}
			for si in sale_items:
				roles = frappe.get_all("Operations Role",
					filters={"sale_item": si, "status": "Active", "project": contract_doc.project},
					pluck="name"
				)
				if not roles:
					continue
				posts = frappe.get_all("Operations Post",
					filters={"project": contract_doc.project, "post_template": ["in", roles], "status": "Active"},
					pluck="name"
				)
				if not posts:
					continue
				ps_sites = frappe.get_all("Post Schedule",
					filters={
						"post": ["in", posts],
						"date": ["between", [start_date, end_date]],
						"post_status": "Planned"
					},
					pluck="site"
				)
				valid_sites_per_item[si] = set(ps_sites)

			# For Shift Hours, fetch duration from Operations Shift
			shift_duration_cache = {}
			if attendance_based_on == "Shift Hours":
				ops_shift_names = list({a.operations_shift for a in attendances if a.operations_shift})
				if ops_shift_names:
					ops_shifts = frappe.get_all("Operations Shift",
						filters={"name": ["in", ops_shift_names]},
						fields=["name", "duration"]
					)
					shift_duration_cache = {s.name: frappe.utils.flt(s.duration) for s in ops_shifts}

			for att in attendances:
				sale_item = att.sale_item
				site = att.site or ""

				# Skip attendance for sites without post schedules
				if sale_item not in valid_sites_per_item:
					continue
				if site not in valid_sites_per_item[sale_item]:
					continue

				item_data.setdefault(sale_item, {}).setdefault(site, {"actual_days": 0.0, "total_hours": 0.0})
				item_data[sale_item][site]["actual_days"] += 1.0
				if attendance_based_on == "Shift Hours":
					item_data[sale_item][site]["total_hours"] += shift_duration_cache.get(att.operations_shift, 0)
				elif attendance_based_on == "Working Hours":
					item_data[sale_item][site]["total_hours"] += frappe.utils.flt(att.working_hours)

	# 2. Calculate quantities and build items list
	si_items = []
	for c_item in contract_doc.get("items"):
		if c_item.item_type != "Service":
			continue

		item_code = c_item.item_code
		ops_roles = frappe.get_all("Operations Role", filters={"project": contract_doc.project, "sale_item": item_code, "status": "Active"}, pluck="name")
		if not ops_roles:
			continue

		# Get operation post names only
		operation_post_names = frappe.get_all(
			"Operations Post",
			filters={
				"project": contract_doc.project,
				"post_template": ["in", ops_roles],
				"status": "Active"
			},
			pluck="name"
		)

		if not operation_post_names:
			continue

		site_map = item_data.get(item_code, {})
		mode = contract_doc.create_sales_invoice_as or "Single Invoice"

		def _add_item_for_site(site_filter_val, actual_days, total_hours):
			ps_filters = {
				"project": contract_doc.project,
				"post": ["in", operation_post_names],
				"date": ["between", [start_date, end_date]],
				"post_status": "Planned",
			}
			if site_filter_val:
				ps_filters["site"] = site_filter_val

			post_schedules = frappe.get_all("Post Schedule", filters=ps_filters)
			required_days = len(post_schedules)

			rate_type = c_item.rate_type
			qty = 0.0

			if rate_type == "Monthly":
				if required_days == 0:
					frappe.throw(frappe._("Post Schedule missing for Operations Role associated with Contract Item {0}.").format(item_code))
				qty = (actual_days / required_days) * frappe.utils.flt(c_item.count)
				if qty > frappe.utils.flt(c_item.count):
					frappe.throw(
						frappe._("Calculated Qty ({0}) for Item {1} exceeds the Contract Item Count ({2}).").format(
							round(qty, 4), item_code, c_item.count
						), title=frappe._("Quantity Exceeded")
					)

			elif rate_type == "Daily":
				qty = actual_days

			elif rate_type == "Hourly":
				qty = total_hours

			if qty > 0:
				company = frappe.defaults.get_user_default("Company") or frappe.db.get_single_value("Global Defaults", "default_company")

				item_defaults = frappe.db.get_value("Item Default", {"parent": item_code, "company": company},
					["income_account", "expense_account"], as_dict=True)

				if not item_defaults:
					item_group = frappe.db.get_value("Item", item_code, "item_group")
					item_defaults = frappe.db.get_value("Item Default", {"parent": item_group, "company": company},
						["income_account", "expense_account"], as_dict=True) or {}

				income_account = item_defaults.get("income_account") or frappe.db.get_value("Company", company, "default_income_account")
				cost_center = frappe.db.get_value("Company", company, "cost_center")
				expense_account = item_defaults.get("expense_account") or frappe.db.get_value("Company", company, "default_expense_account")

				si_items.append({
					"item_code": item_code,
					"item_name": item_code,
					"description": c_item.item_description or c_item.item_name or item_code,
					"qty": qty,
					"uom": c_item.uom,
					"rate": c_item.rate or c_item.item_price,
					"amount": qty * frappe.utils.flt(c_item.rate or c_item.item_price),
					"custom_contract": contract,
					"custom_contract_item": c_item.name,
					"income_account": income_account,
					"cost_center": cost_center,
					"expense_account": expense_account,
					"site": site_filter_val or ""
				})

		if mode in ["Separate Invoice for Each Site", "Separate Item Line for Each Site"]:
			for site, v in site_map.items():
				if site:
					_add_item_for_site(site, v["actual_days"], v["total_hours"])
		else:
			total_actual = sum(v["actual_days"] for v in site_map.values())
			total_hrs = sum(v["total_hours"] for v in site_map.values())
			_add_item_for_site(None, total_actual, total_hrs)

	# Site handling logic
	mode = contract_doc.create_sales_invoice_as or "Single Invoice"
	site_to_return = ""

	if mode == "Single Invoice":
		project_sites = frappe.get_all("Operations Site", filters={"project": contract_doc.project}, pluck="name")
		if len(project_sites) == 1:
			site_to_return = project_sites[0]

		for d in si_items:
			d["site"] = site_to_return # Assign site to item rows as well

	# "Get Items From" pulls into a single invoice, so "Separate Invoice for Each Site" returns all
	# the aggregate site items without a header site. The user can manage sites manually.

	return {
		"items": si_items,
		"project": contract_doc.project,
		"site": site_to_return,
		"currency": contract_doc.currency_ or "KWD"
	}


def bill_due_contracts(result):
	today = frappe.utils.getdate()
	month_start, month_end = frappe.utils.get_first_day(today), frappe.utils.get_last_day(today)
	created, failed, skipped = [], [], []
	contracts = frappe.get_all(
		"Contracts",
		filters={"workflow_state": "Active"},
		fields=["name", "due_date", "month_of_invoice", "invoice_frequency", "start_date"],
		order_by="name",
	)
	for contract in contracts:
		due = str(contract.due_date or "").strip()
		if due.lower() == "end of month":
			if today != month_end:
				continue
		elif due != str(today.day):
			continue
		period = today if contract.month_of_invoice == "Current Month" else frappe.utils.add_months(today, -1)
		months = [period]
		if contract.invoice_frequency == "Quarterly":
			if not contract.start_date:
				continue
			start = frappe.utils.getdate(contract.start_date)
			full_months = (today.year - start.year) * 12 + today.month - start.month
			if frappe.utils.add_months(start, full_months) > today:
				full_months -= 1
			if (full_months + 1) % 3:
				continue
			months = [frappe.utils.add_months(period, -2), frappe.utils.add_months(period, -1), period]
		elif contract.invoice_frequency not in (None, "", "Monthly"):
			continue
		billed = {"contracts": contract.name, "docstatus": ["<", 2]}
		for_period = dict(billed, from_date=["between", [frappe.utils.get_first_day(months[0]), frappe.utils.get_last_day(period)]])
		this_month = dict(billed, from_date=["is", "not set"], posting_date=["between", [month_start, month_end]])
		if frappe.db.exists("Sales Invoice", for_period) or frappe.db.exists("Sales Invoice", this_month):
			skipped.append(contract.name)
			continue
		# Commit per contract, so a contract that fails halfway (one quarter month) leaves no invoice.
		try:
			names = []
			for month in months:
				invoices = generate_sales_invoice(frappe.get_doc("Contracts", contract.name), month.month, month.year)
				if not isinstance(invoices, list):
					invoices = [invoices]
				names += [d.name for d in invoices if d]
			frappe.db.commit()
			created += names
		except Exception:
			frappe.db.rollback()
			failed.append(contract.name)
			frappe.log_error(title="Contracts Invoice: " + contract.name, message=frappe.get_traceback())
			frappe.db.commit()
	result["created"] = created
	result["failed"] = failed
	result["skipped"] = skipped


if task_data.get("in_background"):
	bill_due_contracts(result)
elif bpmn_id:
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=3600,
		job_id="Generate Due Contract Invoices",
		deduplicate=True,
		script_name="Generate Due Contract Invoices",
	)
	result["queued"] = True
""",
	"Contract Lifecycle - Assign Process Task User": """# Gives the next user task to the Process Task user that the retired Contracts Assignment Rules
# ("Based on Process Task", process Others, ERP document Contracts) assigned. With no active
# Process Task the task goes to everyone in the role.
PROCESS_TASKS = {
	"sc_assign_sales": ("Assigning Sales Manager", "Sales Manager"),
	"sc_assign_legal": ("Assigning Legal Manager", "Legal Manager"),
	"sc_assign_finance": ("Assigning Finance Manager", "Finance Manager"),
	"sc_assign_ops": ("Assigning Operations Admin", "Operation Admin"),
}

if bpmn_id:
	task, role = PROCESS_TASKS[bpmn_id]
	user = frappe.db.get_value(
		"Process Task",
		{"erp_document": "Contracts", "process_name": "Others", "task": task, "is_active": 1},
		"employee_user",
	)
	result["assigned_user"] = user or ""
	result["assigned_role"] = "" if user else role
""",
	"Contract Lifecycle - Validate Contract Data": """# Contract checks. Contracts.validate() calls contract_errors() on every save, so these rules refuse
# the save. In a map the same rules run as a gate before the contract leaves Draft, leaves Finance
# review or becomes Active; the gate never throws, it sets contract_valid and the map loops back.
DAYS_OFF_LIMIT = {"Weekly": 6, "Monthly": 29}


def contract_errors(contract, leaving_draft=False, need_items=False):
	errors = []
	state = contract.get("workflow_state")
	if not (contract.get("client") and contract.get("project")):
		errors.append(_("You have to fill Client and Project Before Saving a Contract."))
	if leaving_draft or (state and state != "Draft"):
		missing = []
		if not contract.get("start_date"):
			missing.append(_("Contract Start Date"))
		if not contract.get("end_date"):
			missing.append(_("Contract End Date"))
		if missing:
			errors.append(
				_("Cannot move this contract out of Draft. Please fill the following field(s) first: {0}").format(
					", ".join(missing)
				)
			)

	start, end = contract.get("start_date"), contract.get("end_date")
	if start and end and frappe.utils.getdate(end) < frappe.utils.getdate(start):
		errors.append(
			_("Contract End Date ({0}) cannot be before Contract Start Date ({1}).").format(
				frappe.format(end, {"fieldtype": "Date"}), frappe.format(start, {"fieldtype": "Date"})
			)
		)

	if not contract.get("items"):
		if state == "Submit to Operations Admin":
			errors.append(_("No Contract Items found. Please add items before submitting to Operations Admin."))
		elif need_items or state == "Active":
			errors.append(_("At least one Contract Item is required to set the contract as Active."))

	for row in contract.get("contract_items_operation") or []:
		limit = DAYS_OFF_LIMIT.get(row.days_off_category)
		if limit is not None and (row.no_of_days_off or 0) > limit:
			errors.append(
				_("Contract Items Operation Row {0} - {1}, not able to set No of Days off greater than {2}!").format(
					row.idx, row.days_off_category, limit
				)
			)
		if row.is_daily_operation_handled_by_us == "No" and row.off_type == "Full Month":
			errors.append(
				_("Contract Items Operation Row {0} - Error: If Daily Operations are not handled by us, the Off Type must be set to 'Days Off'.").format(
					row.idx
				)
			)
	return errors


if bpmn_id:
	# After Fill Contract Details items are needed only on the direct activation path.
	need_items = task_data.get("action") == "Activate" if bpmn_id == "task_validate" else True
	errors = contract_errors(doc, leaving_draft=True, need_items=need_items)
	result["contract_valid"] = not errors
	if errors:
		message = "<br>".join(errors)
		doc.add_comment("Comment", message)
		frappe.msgprint(message, title=_("Contract Not Ready"), indicator="orange")
""",
	"Contract Lifecycle - Calculate Contract Dates": """# Contract Termination Decision Period Date = Contract End Date minus the Termination Decision Period
# (months). Contract End Internal Notification Date = that date minus the Internal Notification period
# (months). Either is cleared when its period is empty. Contracts.validate runs calculate_contract_dates()
# on every save; the map step recalculates before Set Active.


def calculate_contract_dates(contract):
	decision_date = None
	if contract.get("contract_termination_decision_period"):
		decision_date = frappe.utils.add_months(
			frappe.utils.getdate(contract.end_date), -int(contract.contract_termination_decision_period)
		)
	notification_date = None
	if contract.get("contract_end_internal_notification") and decision_date:
		notification_date = frappe.utils.add_months(
			frappe.utils.getdate(decision_date), -int(contract.contract_end_internal_notification)
		)
	contract.contract_termination_decision_period_date = decision_date
	contract.contract_end_internal_notification_date = notification_date
	return decision_date, notification_date


if bpmn_id:
	contract = frappe.get_doc("Contracts", doc.name)
	before = (contract.contract_termination_decision_period_date, contract.contract_end_internal_notification_date)
	after = calculate_contract_dates(contract)
	if [frappe.utils.getdate(d) if d else None for d in before] != list(after):
		frappe.db.set_value("Contracts", doc.name, {
			"contract_termination_decision_period_date": after[0],
			"contract_end_internal_notification_date": after[1],
		}, update_modified=False)
""",
	"Contract Lifecycle - Update Project Dates": """# The Project's Expected Start and End Dates follow the contract dates (was
# Contracts.update_project_start_end_date, run on every save). Runs in every map where the contract
# dates are set: Creation and Modification before Set Active, Inactivation after the end date is
# applied, Renewal after the new dates; the Auto-renewal script calls update_project_dates().
# Writes only when the Project dates differ. An end date before the start date is logged and skipped,
# because this write bypasses Project validation.


def update_project_dates(contract):
	if not (contract.get("project") and contract.get("start_date") and contract.get("end_date")):
		return False
	start, end = frappe.utils.getdate(contract.start_date), frappe.utils.getdate(contract.end_date)
	if end < start:
		frappe.log_error(
			title="Contract to Project date sync skipped",
			message="Contract {0} has end_date {1} before start_date {2}; Project {3} was not updated.".format(
				contract.name, end, start, contract.project
			),
		)
		return False
	current = frappe.db.get_value("Project", contract.project, ["expected_start_date", "expected_end_date"], as_dict=True)
	if current and current.expected_start_date and current.expected_end_date and (
		frappe.utils.getdate(current.expected_start_date), frappe.utils.getdate(current.expected_end_date)
	) == (start, end):
		return False
	frappe.db.set_value("Project", contract.project, {"expected_start_date": start, "expected_end_date": end})
	return True


if bpmn_id:
	# Earlier steps write with db.set_value, so read the saved contract.
	result["project_dates_updated"] = update_project_dates(frappe.get_doc("Contracts", doc.name))
""",
	"Contract Creation - Post Return Comment": """# After a Return action (was post_return_comment, which the form called before a Workflow return): posts
# the Return Reason typed on the form as a comment that tags the Process Task user of the role the
# contract goes back to, then clears the field. Never blocks the return.
TARGETS = {
	"Return to Sales Manager": "Assigning Sales Manager",
	"Return to Legal Manager": "Assigning Legal Manager",
	"Return to Finance Manager": "Assigning Finance Manager",
}

action = task_data.get("action") or ""
reason = (doc.get("return_reason") or "").strip()
target = frappe.db.get_value(
	"Process Task",
	{"erp_document": "Contracts", "task": TARGETS.get(action), "process_name": "Others"},
	["employee_user", "employee_name"],
	as_dict=True,
)
mention = ""
if target and target.employee_user:
	mention = (
		'<span class="mention" data-id="{0}" data-value="{1}" data-denotation-char="@" data-is-group="false">'
		'<span><span class="ql-mention-denotation-char">@</span>{1}</span></span>, '
	).format(target.employee_user, target.employee_name)
text = frappe.utils.escape_html(reason) if reason else _("{0} (no reason given).").format(action)
doc.add_comment("Comment", mention + text)
if reason:
	frappe.db.set_value("Contracts", doc.name, "return_reason", "", update_modified=False)
""",
	"Contract Lifecycle - Sync Item Prices": """# Creates or updates one Item Price per Contract Item group (item, UOM, currency, gender, shift hours,
# days off) in Standard Selling for the client, and links each row to it (was Contracts.sync_item_prices,
# run on every save). The insert or update itself goes through save_item_price, which only writes.
from one_fm.api.doc_methods.item_price import save_item_price

PRICE_LIST = "Standard Selling"
DEFAULT_CURRENCY = "KWD"


def variant_attributes(item_code):
	values = {"Gender": None, "Working Hours": None}
	for row in frappe.get_all(
		"Item Variant Attribute",
		filters={"parent": item_code, "attribute": ["in", list(values)]},
		fields=["attribute", "attribute_value"],
	):
		values[row.attribute] = row.attribute_value
	return values["Gender"], values["Working Hours"] or 0


groups = {}
for row in doc.items or []:
	if not row.item_code:
		continue
	gender, shift_hours = variant_attributes(row.item_code)
	days_off = row.get("days_off") or 0
	uom = row.uom or frappe.db.get_value("Item", row.item_code, "stock_uom")
	key = (row.item_code, uom, doc.currency_ or DEFAULT_CURRENCY, gender, shift_hours, days_off)
	group = groups.setdefault(key, {"rate": row.rate, "rows": []})
	group["rate"] = row.rate  # the last row's rate wins, as before
	group["rows"].append(row)

failed = []
for (item_code, uom, currency, gender, shift_hours, days_off), group in groups.items():
	filters = {"item_code": item_code, "price_list": PRICE_LIST, "customer": doc.client, "uom": uom, "currency": currency}
	if gender:
		filters["gender"] = gender
	if shift_hours:
		filters["shift_hours"] = shift_hours
	if days_off and str(days_off) != "0":
		filters["days_off"] = days_off
	filters = {k: v for k, v in filters.items() if v not in (None, "")}

	name = frappe.db.get_value("Item Price", filters, "name")
	if name:
		if frappe.utils.flt(frappe.db.get_value("Item Price", name, "price_list_rate")) != frappe.utils.flt(group["rate"]):
			save_item_price({"price_list_rate": group["rate"]}, name)
	else:
		name = save_item_price({
			"item_code": item_code, "price_list": PRICE_LIST, "customer": doc.client, "uom": uom,
			"currency": currency, "price_list_rate": group["rate"], "gender": gender,
			"shift_hours": shift_hours, "days_off": days_off, "valid_from": frappe.utils.today(), "selling": 1,
		})
		if not name:
			# A duplicate the lookup above missed: reuse the closest match.
			fallback = {"item_code": item_code, "price_list": PRICE_LIST, "customer": doc.client}
			if uom:
				fallback["uom"] = uom
			if currency:
				fallback["currency"] = currency
			name = frappe.db.get_value("Item Price", fallback, "name")
	if not name:
		failed.append(item_code)
		continue
	for row in group["rows"]:
		if row.item_price != name:
			frappe.db.set_value("Contract Item", row.name, "item_price", name, update_modified=False)

if failed:
	frappe.log_error(
		title="Item Price Sync: no Item Price",
		message=f"Contract {doc.name}: no Item Price could be created or found for {', '.join(failed)}.",
	)
result["item_price_sync_failed"] = failed
""",
	"Contract Lifecycle - Create Post Schedules": """# Queues Post Schedules for the project's active posts of the contract's service items, from today to
# the contract end date, through the Operations Post helper (dates that already have one are skipped).
from one_fm.operations.doctype.operations_post.operations_post import create_new_schedule_for_project

if doc.project:
	create_new_schedule_for_project(doc.project)
""",
	"Contract Inactivation - Apply End Date": """# Manual path: writes the end date the Finance Manager entered in the Set Inactive dialog (was
# set_contract_inactive, which saved without validation). The next steps update the Project dates and
# turn auto-renewal off.
end_date = task_data.get("inactivation_end_date")
if end_date:
	frappe.db.set_value("Contracts", doc.name, "end_date", end_date)
	doc.end_date = end_date
	doc.add_comment("Comment", _("Contract End Date set to {0} for inactivation.").format(frappe.format(end_date, {"fieldtype": "Date"})))
""",
	"Contract Inactivation - Check End Date": """# An end date today or earlier inactivates the contract at once. A later end date keeps it Active
# until the day after the end date (set_contract_inactive left it to the daily job, which picked
# contracts whose end date had passed). The timer waits for inactivate_at.
end_date = frappe.utils.getdate(doc.end_date)
result["end_date_passed"] = end_date <= frappe.utils.getdate()
result["inactivate_at"] = str(frappe.utils.add_days(end_date, 1))
""",
	"Contract Inactivation - Check Active Employees": """# Inactivation is blocked while another Active contract uses the same project, or Active employees are
# still on its Sites or Shifts (was check_no_active_employees). Never throws: sets inactivation_blocked,
# tells the inactivation recipients why (was notify_deactivation_blocked) and the map ends with the
# contract still Active. The daily scheduler asks again the next day.
from one_fm.processor import sendemail


def recipients():
	users = [d.user for d in frappe.get_single("Operation Settings").contract_inactivation_recipients]
	users += [d.user for d in doc.notification_members]
	return list(dict.fromkeys(u for u in users if u and u != "Administrator"))


reason = ""
other = frappe.db.exists(
	"Contracts", {"project": doc.project, "workflow_state": "Active", "name": ["!=", doc.name]}
)
if other:
	reason = _("Contract {0} cannot be set to Inactive: Project {1} is also used by the Active contract {2}.").format(
		doc.name, doc.project, other
	)
else:
	Employee = frappe.qb.DocType("Employee")
	Site = frappe.qb.DocType("Operations Site")
	Shift = frappe.qb.DocType("Operations Shift")
	employees = (
		frappe.qb.from_(Employee)
		.select(Employee.name, Employee.employee_name)
		.where(Employee.status == "Active")
		.where(
			Employee.site.isin(frappe.qb.from_(Site).select(Site.name).where(Site.project == doc.project))
			| Employee.shift.isin(frappe.qb.from_(Shift).select(Shift.name).where(Shift.project == doc.project))
		)
	).run(as_dict=True)
	if employees:
		reason = _("Contract {0} cannot be set to Inactive: {1} Active employee(s) are still on its Sites or Shifts. Reassign or off-board them first:").format(
			doc.name, len(employees)
		)
		for e in employees:
			reason += "<br/><a href='/app/employee/{0}'>{0}: {1}</a>".format(e.name, e.employee_name)

result["inactivation_blocked"] = bool(reason)
if reason:
	doc.add_comment("Comment", reason)
	frappe.msgprint(reason, title=_("Contract left Active"), indicator="orange")
	to = recipients()
	if to:
		sendemail(
			recipients=to,
			subject=_("Contract {0} could not be set to Inactive").format(doc.name),
			content=reason,
			reference_doctype="Contracts",
			reference_name=doc.name,
		)
""",
	"Contract Inactivation - Deactivate Operations": """# Switches off the project (Open to Completed, progress Manual) and its Active Sites, Shifts, Roles and
# Posts, recording each one on the contract so a reactivation restores exactly these (was
# Contracts.deactivate_operations). Safe to retry: only rows still Open or Active are touched.
CASCADE_DOCTYPES = ("Operations Site", "Operations Shift", "Operations Role", "Operations Post")
today = frappe.utils.today()


def record(doctype, name, previous_value=None):
	doc.append("deactivated_records", {
		"reference_doctype": doctype,
		"reference_name": name,
		"previous_value": previous_value,
		"deactivated_on": today,
	}).db_insert()


project = frappe.db.get_value("Project", doc.project, ["status", "percent_complete_method"], as_dict=True)
if project and project.status == "Open":
	record("Project", doc.project, frappe.as_json(project))
	frappe.db.set_value("Project", doc.project, {"status": "Completed", "percent_complete_method": "Manual"})

for doctype in CASCADE_DOCTYPES:
	table = frappe.qb.DocType(doctype)
	fields = [table.name]
	if doctype == "Operations Post":
		fields += [table.start_date, table.end_date]
	rows = (
		frappe.qb.from_(table).select(*fields).where(table.project == doc.project).where(table.status == "Active")
	).run(as_dict=True)
	for row in rows:
		previous = None
		if doctype == "Operations Post":
			previous = frappe.as_json({"start_date": str(row.start_date or ""), "end_date": str(row.end_date or "")})
		record(doctype, row.name, previous)
	if rows:
		frappe.qb.update(table).set(table.status, "Inactive").where(table.name.isin([r.name for r in rows])).run()
""",
	"Contract Inactivation - Send Inactivation Email": """# Emails the Operation Settings inactivation recipients and the contract's notification members, listing
# what was switched off (was Contracts.send_inactivation_email).
from one_fm.processor import sendemail

users = [d.user for d in frappe.get_single("Operation Settings").contract_inactivation_recipients]
users += [d.user for d in doc.notification_members]
to = list(dict.fromkeys(u for u in users if u and u != "Administrator"))

if not to:
	frappe.log_error(
		title=_("Contract Inactivation Email Skipped"),
		message=_("No notification members configured for contract {0}. Inactivation email was not sent.").format(doc.name),
	)
else:
	switched_off = {}
	for d in doc.get("deactivated_records") or []:
		if not d.restored_on:
			switched_off.setdefault(d.reference_doctype, []).append(d.reference_name)
	message = frappe.render_template(
		"one_fm/templates/emails/contract_inactivation.html",
		context={
			"contract_id": doc.name,
			"client_name": frappe.db.get_value("Customer", doc.client, "customer_name") or doc.client,
			"end_date": frappe.utils.formatdate(doc.end_date),
			"link": frappe.utils.get_url_to_form("Contracts", doc.name),
			"switched_off": switched_off,
		},
	)
	sendemail(
		recipients=to,
		subject=_("Contract Inactivation Notification — {0}").format(doc.name),
		content=message,
		reference_doctype="Contracts",
		reference_name=doc.name,
	)
""",
	"Contract Inactivation - Cancel Future Post Schedules": """# Deletes the project's Employee Schedules (by project or by one of its shifts) and Post Schedules from
# tomorrow on; today and the past stay (was purge_future_schedules, queued by deactivate_operations).
if doc.project:
	tomorrow = frappe.utils.add_days(frappe.utils.today(), 1)
	ES = frappe.qb.DocType("Employee Schedule")
	Shift = frappe.qb.DocType("Operations Shift")
	frappe.qb.from_(ES).delete().where(ES.date >= tomorrow).where(
		(ES.project == doc.project)
		| ES.shift.isin(frappe.qb.from_(Shift).select(Shift.name).where(Shift.project == doc.project))
	).run()
	PS = frappe.qb.DocType("Post Schedule")
	frappe.qb.from_(PS).delete().where(PS.project == doc.project).where(PS.date >= tomorrow).run()
""",
	"Contract Auto-Deactivation - Request Inactivation": """# Daily (was auto_deactivate_contracts): every Active contract whose end date has passed gets a Contract
# Inactivation Lifecycle instance on the automatic path. A contract that already has an open inactivation
# (a manual one waiting for its end date) is refused by start_contract_process and skipped.
from one_fm.operations.doctype.contracts.contracts import start_contract_process

started, skipped = [], []
for name in frappe.get_all(
	"Contracts", filters={"workflow_state": "Active", "end_date": ["<", frappe.utils.today()]}, pluck="name"
):
	try:
		start_contract_process(name, "contract_inactivation_lifecycle_8a817c25", {"trigger_type": "auto"})
		started.append(name)
	except Exception:
		skipped.append(name)
		frappe.log_error(title=f"Auto Deactivate Contract Error: {name}")
result["started"] = started
result["skipped"] = skipped
""",
	"Contract Lifecycle - Restore Operations": """# Reactivation: switches back on, parent first, only what the inactivation switched off and has not been
# restored (was Contracts.reactivate_operations, run when the state became Active). Posts get the new
# contract window so Create Post Schedules fills it. Runs in the renewal map before Set Active.
CASCADE_DOCTYPES = ("Operations Site", "Operations Shift", "Operations Role", "Operations Post")
pending = [d for d in doc.get("deactivated_records") or [] if not d.restored_on]
# Re-read the window: an earlier step in the same pass may have saved new dates.
window = frappe.db.get_value("Contracts", doc.name, ["start_date", "end_date"], as_dict=True)

for d in pending:
	if d.reference_doctype == "Project" and d.previous_value:
		frappe.db.set_value("Project", d.reference_name, frappe.parse_json(d.previous_value))

for doctype in CASCADE_DOCTYPES:
	names = [d.reference_name for d in pending if d.reference_doctype == doctype]
	if not names:
		continue
	table = frappe.qb.DocType(doctype)
	query = frappe.qb.update(table).set(table.status, "Active").where(table.name.isin(names))
	if doctype == "Operations Post":
		start = max(frappe.utils.getdate(), frappe.utils.getdate(window.start_date))
		query = query.set(table.start_date, start).set(table.end_date, window.end_date)
	query.run()

if pending:
	Record = frappe.qb.DocType("Contract Deactivated Record")
	(
		frappe.qb.update(Record)
		.set(Record.restored_on, frappe.utils.today())
		.where(Record.name.isin([d.name for d in pending]))
	).run()

result["operations_restored"] = len(pending)
""",
	"Contract Modification - Record Request": """# The person who pressed Request Modification picks the route of the change and gets the task back when
# the contract fails validation. The first run also records each operations row's operating days, so the
# end of the map can cancel Post Schedules on days that get unticked.
DAY_FIELDS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

requester = task_data.get("requester") or frappe.session.user
result["requester"] = requester
result["assigned_user"] = requester
result["assigned_role"] = ""
if "operating_days_before" not in task_data:
	result["operating_days_before"] = {
		row.name: [1 if row.get(f) else 0 for f in DAY_FIELDS] if row.select_specific_days else None
		for row in doc.contract_items_operation or []
	}
""",
	"Contract Modification - Cancel Unselected Day Schedules": """# Cancels future Planned Post Schedules that fall on operating days unticked during this change
# (was cancel_unselected_day_schedules, run on every save). Rows that did not use specific days
# before the change are left alone, as before.
DAY_FIELDS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
before = task_data.get("operating_days_before") or {}
today = frappe.utils.getdate()
cancelled = 0

for row in doc.contract_items_operation or []:
	old = before.get(row.name)
	if not row.select_specific_days or not old:
		continue
	unchecked = {i for i, field in enumerate(DAY_FIELDS) if old[i] and not row.get(field)}
	if not unchecked:
		continue
	roles = frappe.get_all(
		"Operations Role",
		filters={"project": doc.project, "sale_item": row.item_code, "status": "Active"},
		pluck="name",
	)
	if not roles:
		continue
	posts = frappe.get_all(
		"Operations Post",
		filters={"project": doc.project, "post_template": ["in", roles], "status": "Active"},
		pluck="name",
	)
	if not posts:
		continue
	names = [
		s.name
		for s in frappe.get_all(
			"Post Schedule",
			filters={"post": ["in", posts], "date": [">=", today], "post_status": "Planned"},
			fields=["name", "date"],
		)
		if frappe.utils.getdate(s.date).weekday() in unchecked
	]
	if names:
		PS = frappe.qb.DocType("Post Schedule")
		(
			frappe.qb.update(PS)
			.set(PS.post_status, "Cancelled")
			.set(PS.modified, frappe.utils.now())
			.set(PS.modified_by, frappe.session.user)
			.where(PS.name.isin(names))
		).run()
		cancelled += len(names)

result["post_schedules_cancelled"] = cancelled
""",
	"Renew Due Auto-renewal Contracts": """# Contract auto-renewal. Every Active contract with Is Auto Renewal set is renewed on its Contract
# Termination Decision Period Date, or on its Contract End Date (the date a contract with no decision
# period reaches). This is the old auto_renew_contracts and renew_contracts_by_termination_date jobs.
# The new period starts the day after the current end date and has as many days as the current period.
# The current dates are kept as a Contract Date row and the contract is saved, so its duration and its
# decision and notification dates follow the new period; the Project dates follow through the script
# Contract Lifecycle - Update Project Dates.
# Each renewed contract then gets one long job that makes the project's post schedules for the new
# period and copies the employee schedules of the current period into it, and the contract
# reminder recipients get a confirmation email.
# The timer sweep stops after 5 minutes, so the map pass only queues this script on the long queue;
# the queued pass has in_background set and renews. A contract that fails is logged and the rest run.
# extend_contract_schedules is also run by the Contract Renewal Lifecycle after a manual renewal.

SCRIPT_NAME = "Renew Due Auto-renewal Contracts"


def renewal_period(start_date, end_date):
	start_date, end_date = frappe.utils.getdate(start_date), frappe.utils.getdate(end_date)
	days = frappe.utils.date_diff(end_date, start_date)
	return frappe.utils.add_days(end_date, 1), frappe.utils.add_days(end_date, days + 1)


def due_contracts(today):
	return frappe.get_all(
		"Contracts",
		filters={"workflow_state": "Active", "is_auto_renewal": 1},
		or_filters={"end_date": today, "contract_termination_decision_period_date": today},
		order_by="start_date",
		pluck="name",
	)


def renew_contract(name):
	contract = frappe.get_doc("Contracts", name)
	old_start, old_end = contract.start_date, contract.end_date
	contract.append("contract_date", {"contract_start_date": old_start, "contract_end_date": old_end})
	contract.start_date, contract.end_date = renewal_period(old_start, old_end)
	contract.save()
	from one_fm.one_fm.processa_rules import site_rules

	rules = site_rules("Contract Lifecycle - Update Project Dates")
	if rules is None:
		frappe.throw("The Server Script Contract Lifecycle - Update Project Dates is missing. Import the Contract Creation Lifecycle process configuration.")
	rules["update_project_dates"](contract)
	return contract, old_start, old_end


def copy_employee_schedules(project, old_start, old_end, new_start, new_end):
	# Each schedule of an Active employee in the old period is copied the same number of days forward,
	# when the new date falls in the new period and the employee has no schedule on it yet.
	shift_days = frappe.utils.date_diff(new_start, old_start)
	new_start, new_end = frappe.utils.getdate(new_start), frappe.utils.getdate(new_end)
	ES = frappe.qb.DocType("Employee Schedule")
	Employee = frappe.qb.DocType("Employee")
	rows = (
		frappe.qb.from_(ES)
		.join(Employee).on(ES.employee == Employee.name)
		.select(
			ES.employee, ES.employee_availability, ES.employee_name, ES.department, ES.date,
			ES.operations_role, ES.post_abbrv, ES.shift, ES.shift_type, ES.site, ES.roster_type,
		)
		.where(ES.project == project)
		.where(Employee.status == "Active")
		.where(ES.date.between(old_start, old_end))
	).run(as_dict=True)
	for row in rows:
		new_date = frappe.utils.add_days(row.date, shift_days)
		if frappe.db.exists("Employee Schedule", {"employee": row.employee, "date": new_date}):
			continue
		if not new_start <= frappe.utils.getdate(new_date) <= new_end:
			continue
		row.update({"doctype": "Employee Schedule", "date": new_date})
		frappe.get_doc(row).insert()
		frappe.db.commit()


def extend_contract_schedules(contract, old_start, old_end, copy_employees=True):
	# Long job, one per renewed contract (queued through one_fm.one_fm.processa_rules.run_rule).
	from one_fm.operations.doctype.operations_post.operations_post import create_new_schedule_for_project

	renewed = frappe.db.get_value("Contracts", contract, ["project", "start_date", "end_date"], as_dict=True)
	create_new_schedule_for_project(renewed.project)
	if copy_employees:
		copy_employee_schedules(renewed.project, old_start, old_end, renewed.start_date, renewed.end_date)


def queue_extend_contract_schedules(contract, old_start, old_end, copy_employees=True):
	frappe.enqueue(
		"one_fm.one_fm.processa_rules.run_rule",
		queue="long",
		timeout=6000,
		job_id="Contract renewal schedules " + contract,
		deduplicate=True,
		script_name=SCRIPT_NAME,
		function="extend_contract_schedules",
		contract=contract,
		old_start=str(old_start),
		old_end=str(old_end),
		copy_employees=copy_employees,
	)


def send_renewal_confirmation(contract, old_start, old_end):
	# Recipients: the contract reminder recipients (ONEFM General Setting > Notify Contract Expiry Users).
	recipients = list(set(frappe.get_all(
		"Action User", {"parent": "ONEFM General Setting", "parenttype": "ONEFM General Setting"}, pluck="user"
	)))
	if not recipients:
		return
	from one_fm.processor import sendemail

	sendemail(
		recipients=recipients,
		subject="Contract Auto-renewed — {0}".format(contract.name),
		content=(
			"<p>Contract <a href='{0}'>{1}</a> was renewed automatically.</p>"
			"<p>Previous period: {2} to {3}<br>New period: {4} to {5}</p>"
		).format(
			frappe.utils.get_url_to_form("Contracts", contract.name), contract.name,
			frappe.utils.formatdate(old_start), frappe.utils.formatdate(old_end),
			frappe.utils.formatdate(contract.start_date), frappe.utils.formatdate(contract.end_date),
		),
		reference_doctype="Contracts",
		reference_name=contract.name,
		is_scheduler_email=True,
	)


def renew_due_contracts(result):
	renewed, failed = [], []
	for name in due_contracts(frappe.utils.getdate()):
		try:
			contract, old_start, old_end = renew_contract(name)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			failed.append(name)
			frappe.log_error(title="Contract Auto-renewal: " + name, message=frappe.get_traceback())
			frappe.db.commit()
			continue
		renewed.append(name)
		queue_extend_contract_schedules(name, old_start, old_end)
		try:
			send_renewal_confirmation(contract, old_start, old_end)
		except Exception:
			frappe.log_error(title="Contract Auto-renewal Email: " + name, message=frappe.get_traceback())
	result["renewed"] = renewed
	result["failed"] = failed


if task_data.get("in_background"):
	renew_due_contracts(result)
elif bpmn_id:
	frappe.enqueue(
		"one_fm.grd.processa.run_server_script_in_background",
		queue="long",
		timeout=3600,
		job_id=SCRIPT_NAME,
		deduplicate=True,
		script_name=SCRIPT_NAME,
	)
	result["queued"] = True
""",
	"Validate Contract Renewal Dates": """# Gate after the Renew Contract button. The button passes renewal_start_date, renewal_end_date,
# terms_changed and renewal_requested_by. A renewal needs both dates, an end after the start, and no
# overlap with another Active contract of the same project. It never throws: renewal_dates_valid is
# False and the reason is shown to the requester, and the map ends at Renewal Refused.
# A valid request is written to the contract timeline so the approvers see what they approve.
start = task_data.get("renewal_start_date")
end = task_data.get("renewal_end_date")
reason = ""

if doc.workflow_state not in ("Active", "Inactive"):
	reason = _("Only an Active or Inactive contract can be renewed.")
elif not (start and end):
	reason = _("Both the Renewal Start Date and the Renewal End Date are required.")
elif frappe.utils.getdate(end) <= frappe.utils.getdate(start):
	reason = _("The Renewal End Date must be after the Renewal Start Date.")
else:
	overlapping = frappe.get_all(
		"Contracts",
		filters={
			"name": ["!=", context_docname],
			"project": doc.project,
			"workflow_state": "Active",
			"start_date": ["<=", end],
			"end_date": [">=", start],
		},
		pluck="name",
		limit=1,
	)
	if doc.project and overlapping:
		reason = _("The renewal dates overlap the Active contract {0} of the same project.").format(overlapping[0])

result["renewal_dates_valid"] = not reason
# An Inactive contract is reactivated through the Contract Creation approvals, as the old Set as Active did.
result["contract_inactive"] = doc.workflow_state == "Inactive"
if reason:
	frappe.msgprint(reason, title=_("Renewal refused"), indicator="red")
else:
	frappe.get_doc("Contracts", context_docname).add_comment(
		"Comment",
		_("Renewal requested by {0}: {1} to {2}. Terms change: {3}.").format(
			task_data.get("renewal_requested_by"),
			frappe.utils.formatdate(start),
			frappe.utils.formatdate(end),
			_("Yes") if task_data.get("terms_changed") else _("No"),
		),
	)
""",
	"Assign Contract Renewal Step": """# Opens the next approval to every holder of the role, by the shape id of this script task.
result["assigned_user"] = ""
result["assigned_role"] = {
	"as_finance_approve": "Finance Manager",
	"as_legal_review": "Legal Manager",
	"as_finance_review": "Finance Manager",
	"as_operations_review": "Operation Admin",
}.get(bpmn_id, "")
""",
	"Contract Renewal - Send for Reactivation Approval": """# Inactive contract (was the old Set as Active): keeps the current dates as a Contract Date row, writes the
# renewal dates, then starts the Contract Creation Lifecycle on it, so it goes through Draft, Submit to Legal
# Manager, Submit to Finance Manager, Submit to Operations Admin and Active. That map recalculates the
# decision/notification and Project dates and restores the contract's operations when it becomes Active.
# The dates are written without a save: a save while this process is starting would message it before it
# has a state.
from one_fm.operations.doctype.contracts.contracts import start_contract_process

start = frappe.utils.getdate(task_data.get("renewal_start_date"))
end = frappe.utils.getdate(task_data.get("renewal_end_date"))
contract = frappe.get_doc("Contracts", context_docname)

if (frappe.utils.getdate(contract.start_date), frappe.utils.getdate(contract.end_date)) != (start, end):
	row = contract.append("contract_date", {"contract_start_date": contract.start_date, "contract_end_date": contract.end_date})
	row.db_insert()
	contract.start_date, contract.end_date = start, end
	contract.calculate_contract_duration()
	frappe.db.set_value("Contracts", context_docname, {
		"start_date": start,
		"end_date": end,
		"duration": contract.duration,
		"duration_in_days": contract.duration_in_days,
	})

started = start_contract_process(
	context_docname, "contract_creation_lifecycle_c11b5e6c", {"reactivation_requested_by": task_data.get("renewal_requested_by")}
)
contract.add_comment("Comment", _("Sent for reactivation approval with the new dates {0} to {1}. The contract starts again from Draft.").format(
	frappe.utils.formatdate(start), frappe.utils.formatdate(end)))
result["reactivation_process"] = (started or {}).get("instance", "")
""",
	"Apply Contract Renewal Dates": """# After the last approval: keep the current dates as a Contract Date row and set the approved
# renewal dates, through a normal save so duration and decision/notification dates follow (the next
# step, Contract Lifecycle - Update Project Dates, moves the Project dates). Runs as the last approver. Safe to retry: a contract that already has the renewal dates
# is left as it is.
start = frappe.utils.getdate(task_data.get("renewal_start_date"))
end = frappe.utils.getdate(task_data.get("renewal_end_date"))
contract = frappe.get_doc("Contracts", context_docname)

if (frappe.utils.getdate(contract.start_date), frappe.utils.getdate(contract.end_date)) != (start, end):
	result["renewal_old_start_date"] = str(contract.start_date)
	result["renewal_old_end_date"] = str(contract.end_date)
	contract.append("contract_date", {"contract_start_date": contract.start_date, "contract_end_date": contract.end_date})
	contract.start_date, contract.end_date = start, end
	contract.save()
""",
	"Extend Contract Renewal Schedules": """# After Set Active: one long job makes the project's post schedules for the renewed period. The job
# is the extend_contract_schedules rule of the Contract Auto-renewal Lifecycle script, so both
# renewals build schedules the same way. Employee schedules are not copied here (COPY_EMPLOYEES):
# the approver who runs this step has no create right on Employee Schedule, and an Inactive
# contract's employees have moved on. Stops loudly when the rule script is missing.
RULES = "Renew Due Auto-renewal Contracts"
COPY_EMPLOYEES = False

if not frappe.db.exists("Server Script", RULES):
	frappe.throw(_("The Server Script {0} is missing. Import the Contract Auto-renewal Lifecycle configuration and retry.").format(RULES))

frappe.enqueue(
	"one_fm.one_fm.processa_rules.run_rule",
	queue="long",
	timeout=6000,
	job_id="Contract renewal schedules " + context_docname,
	deduplicate=True,
	script_name=RULES,
	function="extend_contract_schedules",
	contract=context_docname,
	old_start=task_data.get("renewal_old_start_date"),
	old_end=task_data.get("renewal_old_end_date"),
	copy_employees=COPY_EMPLOYEES,
)
""",
	"Send Contract Renewal Reminders": r"""# Contract renewal reminders (the old send_contract_reminders job, version-15 copy).
# Every Active contract whose Contract End Internal Notification Date is today gets its own email,
# so each renewal can be followed on its own. To: the first Notify Contract Expiry User on ONEFM
# General Setting; CC: the other users there plus the Contract Notification CC mailboxes.
# Nothing is sent when no user is set, or when scheduler emails are switched off on ONEFM General
# Setting. A contract that fails is logged and the rest are sent; a failure before any email
# raises, so the run shows as Errored instead of passing silently.


def notification_cc():
	# Comma, semicolon or newline separated mailboxes on ONEFM General Setting > Contract Notification CC.
	if not frappe.get_meta("ONEFM General Setting").has_field("contract_notification_cc"):
		return []
	raw = frappe.db.get_single_value("ONEFM General Setting", "contract_notification_cc") or ""
	emails = []
	for part in raw.replace("\n", ",").replace(";", ",").split(","):
		email = part.strip()
		if email and email not in emails:
			emails.append(email)
	return emails


def send_contract_reminders():
	from one_fm.processor import sendemail
	from one_fm.utils import get_field_with_label

	contracts = frappe.get_all(
		"Contracts",
		{"contract_end_internal_notification_date": frappe.utils.getdate(), "workflow_state": "Active"},
		[
			"contract_end_internal_notification", "contract_end_internal_notification_date",
			"contract_termination_decision_period", "contract_termination_decision_period_date",
			"name", "start_date", "end_date", "duration", "client", "contract",
		],
	)
	users = list(set(frappe.get_all(
		"Action User", {"parent": "ONEFM General Setting", "parenttype": "ONEFM General Setting"}, pluck="user"
	)))
	if not users or not contracts:
		return []

	cc = users[1:]
	for email in notification_cc():
		if email not in cc and email != users[0]:
			cc.append(email)

	def label(fieldname, value):
		return get_field_with_label("Contracts", fieldname, value)

	def date_str(value):
		return frappe.utils.get_date_str(value) if value else None

	sent = []
	for c in contracts:
		try:
			context = {"contracts_list": [{
				"project": c.client,
				"contract_end_internal_notif_period": label("contract_end_internal_notification", c.contract_end_internal_notification),
				"start_date": date_str(c.start_date),
				"contract_end_internal_notif_date": label("contract_end_internal_notification_date", date_str(c.contract_end_internal_notification_date)),
				"contract_termination_decision_period": label("contract_termination_decision_period", c.contract_termination_decision_period),
				"contract_termination_decision_date": label("contract_termination_decision_period_date", date_str(c.contract_termination_decision_period_date)),
				"end_date": date_str(c.end_date),
				"duration": c.duration,
				"document_id": c.name,
				"link": frappe.utils.get_url_to_form("Contracts", c.name),
				"attachment": frappe.utils.get_url(c.contract) if c.contract else None,
			}]}
			sendemail(
				recipients=[users[0]],
				cc=cc or None,
				subject="Contract Internal Notification Period for Expiring Contracts — {0}".format(c.name),
				content=frappe.render_template("one_fm/templates/emails/contracts_reminder.html", context=context),
				is_scheduler_email=True,
				expose_recipients="header",
			)
			sent.append(c.name)
		except Exception:
			frappe.log_error(message=frappe.get_traceback(), title="Contract Reminder Error: {0}".format(c.name))
	return sent


if bpmn_id:
	result["reminded"] = send_contract_reminders()
""",
}


def load(script_name):
	"""The functions the script defines, loaded the way processa_rules.site_rules does: no map step."""
	namespace = {"frappe": frappe, "_": frappe._, "doc": frappe._dict(), "task_data": {}, "result": {}, "bpmn_id": "",
		"context_doctype": "", "context_docname": ""}
	exec(SCRIPTS[script_name], namespace)
	return namespace


def run(script_name, doc=None, bpmn_id="step", task_data=None):
	"""Run the script as a map step and return its result."""
	doc = doc if doc is not None else frappe._dict()
	namespace = {"frappe": frappe, "_": frappe._, "doc": doc, "task_data": task_data or {}, "result": {},
		"bpmn_id": bpmn_id, "context_doctype": "Contracts", "context_docname": doc.get("name")}
	exec(SCRIPTS[script_name], namespace)
	return namespace["result"]


def fake_doc(**fields):
	"""A context doc whose comments are recorded."""
	doc = frappe._dict(fields)
	doc.add_comment = MagicMock()
	return doc


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)

	def test_the_scripts_never_ask_the_validator_for_ignore_permissions(self):
		for name, body in SCRIPTS.items():
			self.assertNotIn("ignore_permissions", body, name)


from frappe.utils import getdate


class FakeContract:
	calls = []

	def __init__(self, name, fail=False):
		self.name, self.fail = name, fail


def fake_generate_sales_invoice(contract, month, year, attendance_based_on="Attendance Status"):
	FakeContract.calls.append((contract.name, month, year))
	if contract.fail:
		raise frappe.ValidationError("Post Schedule missing")
	return frappe._dict(name="SINV-" + contract.name)


class TestGenerateDueContractInvoices(FrappeTestCase):
	def generate(self, today, contracts, failing=(), billed=()):
		"""contracts: (name, due_date, month_of_invoice[, invoice_frequency[, start_date]])"""
		FakeContract.calls = []
		rows = []
		for c in contracts:
			c = tuple(c) + (None,) * (5 - len(c))
			rows.append(frappe._dict(name=c[0], due_date=c[1], month_of_invoice=c[2], invoice_frequency=c[3], start_date=c[4] and getdate(c[4])))
		exists_calls = []

		def exists(dt, filters):
			exists_calls.append(filters)
			return filters["contracts"] in billed

		namespace = load("Generate Due Contract Invoices")
		namespace["generate_sales_invoice"] = fake_generate_sales_invoice
		result = {}
		with patch("frappe.utils.getdate", side_effect=lambda d=None: getdate(d) if d else getdate(today)), \
				patch("frappe.get_all", return_value=rows), patch("frappe.db.exists", side_effect=exists), \
				patch("frappe.get_doc", side_effect=lambda dt, n: FakeContract(n, n in failing)), patch("frappe.log_error") as log, \
				patch("frappe.db.commit") as commit, patch("frappe.db.rollback") as rollback:
			namespace["bill_due_contracts"](result)
		self.exists_calls = exists_calls
		self.commit, self.rollback = commit, rollback
		return result, FakeContract.calls, log

	def test_bills_contracts_due_today_for_their_month(self):
		result, calls, _log = self.generate("2026-11-05", [("A", "5", "Current Month"), ("B", "5", "Previous Month"), ("C", "6", "Current Month")])
		self.assertEqual(calls, [("A", 11, 2026), ("B", 10, 2026)])
		self.assertEqual(result["created"], ["SINV-A", "SINV-B"])

	def test_previous_month_in_january_is_last_december(self):
		_result, calls, _log = self.generate("2027-01-05", [("A", "5", "Previous Month")])
		self.assertEqual(calls, [("A", 12, 2026)])

	def test_end_of_month_only_on_the_last_day(self):
		_r, calls, _l = self.generate("2026-11-29", [("A", "End of Month", "Current Month")])
		self.assertEqual(calls, [])
		_r, calls, _l = self.generate("2026-11-30", [("A", "End of Month", "Current Month")])
		self.assertEqual(calls, [("A", 11, 2026)])

	def test_a_failing_contract_is_logged_and_the_rest_run(self):
		result, calls, log = self.generate("2026-11-05", [("A", "5", "Current Month"), ("B", "5", "Current Month")], failing=("A",))
		self.assertEqual([c[0] for c in calls], ["A", "B"])
		self.assertEqual(result["failed"], ["A"])
		self.assertEqual(result["created"], ["SINV-B"])
		self.assertEqual(log.call_count, 1)
		self.assertEqual(self.rollback.call_count, 1)

	def test_a_quarter_that_fails_halfway_keeps_no_invoice(self):
		def second_month_fails(contract, month, year, attendance_based_on="Attendance Status"):
			if month == 2:
				raise frappe.ValidationError("Post Schedule missing")
			return frappe._dict(name=f"SINV-{month}")

		FakeContract.calls = []
		namespace = load("Generate Due Contract Invoices")
		namespace["generate_sales_invoice"] = second_month_fails
		result = {}
		row = frappe._dict(name="Q", due_date="10", month_of_invoice="Current Month", invoice_frequency="Quarterly", start_date=getdate("2026-01-10"))
		with patch("frappe.utils.getdate", side_effect=lambda d=None: getdate(d) if d else getdate("2026-03-10")), \
				patch("frappe.get_all", return_value=[row]), patch("frappe.db.exists", return_value=False), \
				patch("frappe.get_doc", side_effect=lambda dt, n: FakeContract(n)), patch("frappe.log_error"), \
				patch("frappe.db.commit"), patch("frappe.db.rollback") as rollback:
			namespace["bill_due_contracts"](result)
		rollback.assert_called_once()
		self.assertEqual(result["created"], [])
		self.assertEqual(result["failed"], ["Q"])

	def test_the_map_pass_only_queues_the_run(self):
		namespace = {"frappe": frappe, "doc": frappe._dict(), "task_data": {}, "result": {}, "bpmn_id": "generate"}
		with patch("frappe.enqueue") as enqueue, patch("frappe.get_all") as get_all:
			exec(SCRIPTS["Generate Due Contract Invoices"], namespace)
		get_all.assert_not_called()
		self.assertEqual(enqueue.call_args.kwargs["script_name"], "Generate Due Contract Invoices")
		self.assertTrue(namespace["result"]["queued"])

	def test_the_queued_pass_bills_without_a_bpmn_id(self):
		# run_server_script_in_background passes no bpmn_id; the script must not read it there.
		namespace = {"frappe": frappe, "doc": frappe._dict(), "task_data": {"in_background": True}, "result": {}}
		with patch("frappe.get_all", return_value=[]) as get_all, patch("frappe.enqueue") as enqueue:
			exec(SCRIPTS["Generate Due Contract Invoices"], namespace)
		get_all.assert_called_once()
		enqueue.assert_not_called()
		self.assertEqual(namespace["result"]["created"], [])

	def test_monthly_and_blank_frequency_bill_every_due_date_yearly_does_not(self):
		_r, calls, _l = self.generate("2026-11-05", [("A", "5", "Current Month", "Monthly"), ("B", "5", "Current Month", ""), ("C", "5", "Current Month", "Yearly")])
		self.assertEqual(calls, [("A", 11, 2026), ("B", 11, 2026)])

	def test_quarterly_bills_three_months_when_the_old_job_did(self):
		# Started 2026-01-10: on 2026-03-10 two full months have passed, plus one makes 3.
		_r, calls, _l = self.generate("2026-03-10", [("Q", "10", "Current Month", "Quarterly", "2026-01-10")])
		self.assertEqual(calls, [("Q", 1, 2026), ("Q", 2, 2026), ("Q", 3, 2026)])
		self.assertEqual(self.exists_calls[0]["from_date"], ["between", [getdate("2026-01-01"), getdate("2026-03-31")]])
		_r, calls, _l = self.generate("2026-03-10", [("Q", "10", "Previous Month", "Quarterly", "2026-01-10")])
		self.assertEqual(calls, [("Q", 12, 2025), ("Q", 1, 2026), ("Q", 2, 2026)])

	def test_quarterly_skips_the_other_months(self):
		for today in ("2026-02-10", "2026-04-10", "2026-05-10"):
			_r, calls, _l = self.generate(today, [("Q", "10", "Current Month", "Quarterly", "2026-01-10")])
			self.assertEqual(calls, [], today)
		# One day short of the third full month still counts two, as relativedelta did.
		_r, calls, _l = self.generate("2026-03-09", [("Q", "9", "Current Month", "Quarterly", "2026-01-10")])
		self.assertEqual(calls, [])
		_r, calls, _l = self.generate("2026-06-10", [("Q", "10", "Current Month", "Quarterly", "2026-01-10")])
		self.assertEqual(len(calls), 3)

	def test_quarterly_without_start_date_is_not_billed(self):
		_r, calls, _l = self.generate("2026-03-10", [("Q", "10", "Current Month", "Quarterly", None)])
		self.assertEqual(calls, [])

	def test_contract_already_billed_for_the_period_is_skipped(self):
		result, calls, _l = self.generate("2026-11-05", [("A", "5", "Current Month"), ("B", "5", "Current Month")], billed=("A",))
		self.assertEqual(calls, [("B", 11, 2026)])
		self.assertEqual(result["skipped"], ["A"])

	def test_billed_check_covers_the_period_and_this_months_undated_invoices(self):
		self.generate("2026-11-05", [("B", "5", "Previous Month")])
		for_period, this_month = self.exists_calls
		self.assertEqual(for_period, {"contracts": "B", "docstatus": ["<", 2], "from_date": ["between", [getdate("2026-10-01"), getdate("2026-10-31")]]})
		self.assertEqual(this_month, {"contracts": "B", "docstatus": ["<", 2], "from_date": ["is", "not set"], "posting_date": ["between", [getdate("2026-11-01"), getdate("2026-11-30")]]})

	def test_the_script_defines_the_ported_rules_but_runs_nothing_outside_the_map(self):
		with patch("frappe.get_all") as get_all:
			namespace = load("Generate Due Contract Invoices")
		get_all.assert_not_called()
		for name in ("generate_sales_invoice", "get_contract_invoice_items", "get_billable_quantity_for_item",
				"get_post_schedules_for_item", "get_post_name_for_item"):
			self.assertTrue(callable(namespace[name]), name)


class TestPortedBillingRules(FrappeTestCase):
	def test_no_post_schedules_means_no_quantity(self):
		rule = load("Generate Due Contract Invoices")["get_billable_quantity_for_item"]
		self.assertEqual(rule("I", "Monthly", 1, [], "P", getdate("2026-11-01"), getdate("2026-11-30")), 0)
		self.assertEqual(rule("I", "Monthly", 1, [], "P", getdate("2026-11-01"), getdate("2026-11-30"), group_by_site=True), {})

	def test_monthly_quantity_is_the_planned_post_schedules_of_the_site(self):
		rule = load("Generate Due Contract Invoices")["get_billable_quantity_for_item"]
		schedules = [frappe._dict(site="S1"), frappe._dict(site="S1"), frappe._dict(site="S2")]
		with patch("frappe.db.get_all", return_value=[]), patch("frappe.db.get_list", return_value=["R"]), \
				patch("frappe.db.count", return_value=0):
			quantities = rule("I", "Monthly", 3, schedules, "P", getdate("2026-11-01"), getdate("2026-11-30"), group_by_site=True)
		self.assertEqual(quantities, {"S1": 2, "S2": 1})

	def test_a_contract_with_nothing_to_bill_stops_loudly(self):
		rule = load("Generate Due Contract Invoices")["generate_sales_invoice"]
		contract = frappe._dict(create_sales_invoice_as="Single Invoice", client="C", project="P", name="K", currency_=None, price_list=None, items=[])
		with patch("frappe.new_doc", return_value=frappe._dict(items=[])):
			with self.assertRaises(frappe.ValidationError):
				rule(contract, 11, 2026)

	def test_get_contract_invoice_items_rejects_an_unknown_month(self):
		rule = load("Generate Due Contract Invoices")["get_contract_invoice_items"]
		with patch("frappe.get_doc", return_value=frappe._dict()):
			with self.assertRaises(frappe.ValidationError):
				rule("K", "Smarch", 2026)


class TestControllersAreThinTriggers(FrappeTestCase):
	def test_generate_sales_invoice_calls_the_site_function(self):
		from one_fm.operations.doctype.contracts.contracts import Contracts

		function = MagicMock(return_value="SINV")
		contract = MagicMock()
		with patch("one_fm.one_fm.processa_rules.site_rules", return_value={"generate_sales_invoice": function}) as rules, \
				patch("frappe.has_permission", return_value=True) as permitted:
			result = Contracts.generate_sales_invoice(contract, 11, 2026, "Shift Hours")
		rules.assert_called_once_with("Generate Due Contract Invoices")
		permitted.assert_called_once_with("Sales Invoice", "create", throw=True)
		function.assert_called_once_with(contract, 11, 2026, "Shift Hours")
		self.assertEqual(result, "SINV")

	def test_generate_sales_invoice_stops_loudly_when_the_script_is_missing(self):
		from one_fm.operations.doctype.contracts.contracts import Contracts

		with patch("one_fm.one_fm.processa_rules.site_rules", return_value=None), patch("frappe.has_permission", return_value=True):
			with self.assertRaises(frappe.ValidationError):
				Contracts.generate_sales_invoice(MagicMock(), 11, 2026)

	def test_generate_sales_invoice_checks_permission_before_anything(self):
		from one_fm.operations.doctype.contracts.contracts import Contracts

		with patch("frappe.has_permission", side_effect=frappe.PermissionError), \
				patch("one_fm.one_fm.processa_rules.site_rules") as rules:
			with self.assertRaises(frappe.PermissionError):
				Contracts.generate_sales_invoice(MagicMock(), 11, 2026)
		rules.assert_not_called()

	def test_get_contract_invoice_items_calls_the_site_function(self):
		from one_fm.overrides.get_items_from_contracts import get_contract_invoice_items

		function = MagicMock(return_value={"items": []})
		with patch("one_fm.one_fm.processa_rules.site_rules", return_value={"get_contract_invoice_items": function}), \
				patch("frappe.has_permission", return_value=True) as permitted:
			result = get_contract_invoice_items("K", "November", 2026, "Working Hours")
		permitted.assert_called_once_with("Contracts", "read", doc="K", throw=True)
		function.assert_called_once_with("K", "November", 2026, "Working Hours")
		self.assertEqual(result, {"items": []})

	def test_get_contract_invoice_items_stops_loudly_when_the_script_is_missing(self):
		from one_fm.overrides.get_items_from_contracts import get_contract_invoice_items

		with patch("one_fm.one_fm.processa_rules.site_rules", return_value=None), patch("frappe.has_permission", return_value=True):
			with self.assertRaises(frappe.ValidationError):
				get_contract_invoice_items("K", "November", 2026)

	def test_active_contracts_for_customer_needs_read_permission(self):
		from one_fm.overrides.get_items_from_contracts import get_active_contracts_for_customer

		with patch("frappe.has_permission", side_effect=frappe.PermissionError):
			with self.assertRaises(frappe.PermissionError):
				get_active_contracts_for_customer("C")

	def test_get_si_contracts_items_is_gone(self):
		from one_fm.operations.doctype.contracts import contracts

		self.assertFalse(hasattr(contracts, "get_si_contracts_items"))

	def test_the_moved_billing_helpers_are_gone_from_python(self):
		from one_fm.operations.doctype.contracts import contracts

		for name in ("get_billable_quantity_for_item", "get_post_schedules_for_item", "get_post_name_for_item"):
			self.assertFalse(hasattr(contracts, name), name)


class TestGeneratorSavesOnce(FrappeTestCase):
	def test_generator_does_not_save_after_insert(self):
		# A second save() wrote the stale workflow_state over the Draft the map sets on insert.
		import os

		with open(os.path.join(os.path.dirname(__file__), "contracts.py")) as f:
			self.assertNotIn("sales_invoice_doc.save()", f.read())


class TestCalculateContractDates(FrappeTestCase):
	def calculate(self, **fields):
		contract = frappe._dict(fields)
		load("Contract Lifecycle - Calculate Contract Dates")["calculate_contract_dates"](contract)
		return contract

	def test_decision_and_notification_dates_count_back_from_the_end_date(self):
		contract = self.calculate(end_date="2027-12-31", contract_termination_decision_period=3, contract_end_internal_notification=1)
		self.assertEqual(str(contract.contract_termination_decision_period_date), "2027-09-30")
		self.assertEqual(str(contract.contract_end_internal_notification_date), "2027-08-30")

	def test_empty_periods_clear_the_dates(self):
		contract = self.calculate(
			end_date="2027-12-31", contract_termination_decision_period_date="2027-01-01",
			contract_end_internal_notification_date="2026-12-01",
		)
		self.assertIsNone(contract.contract_termination_decision_period_date)
		self.assertIsNone(contract.contract_end_internal_notification_date)

	def test_the_map_step_writes_only_a_change(self):
		saved = frappe._dict(end_date="2027-12-31", contract_termination_decision_period=3, contract_end_internal_notification=1,
			contract_termination_decision_period_date=getdate("2027-09-30"), contract_end_internal_notification_date=getdate("2027-08-30"))
		with patch("frappe.get_doc", return_value=saved), patch("frappe.db.set_value") as set_value:
			run("Contract Lifecycle - Calculate Contract Dates", frappe._dict(name="K"))
		set_value.assert_not_called()
		saved.contract_termination_decision_period = 2
		with patch("frappe.get_doc", return_value=saved), patch("frappe.db.set_value") as set_value:
			run("Contract Lifecycle - Calculate Contract Dates", frappe._dict(name="K"))
		set_value.assert_called_once()


class TestValidateContractData(FrappeTestCase):
	def errors(self, **fields):
		contract = frappe._dict({"client": "C", "project": "P", "start_date": "2027-01-01", "end_date": "2027-12-31",
			"workflow_state": "Draft", "items": [frappe._dict(item_code="I")], **fields})
		return load("Contract Lifecycle - Validate Contract Data")["contract_errors"](contract)

	def operations_row(self, **fields):
		return frappe._dict({"idx": 1, "days_off_category": "Weekly", "no_of_days_off": 0, **fields})

	def test_a_valid_contract_has_no_errors(self):
		self.assertEqual(self.errors(), [])
		self.assertEqual(self.errors(workflow_state="Active"), [])

	def test_client_and_project_are_required(self):
		self.assertEqual(len(self.errors(project=None)), 1)

	def test_dates_are_required_out_of_draft(self):
		self.assertEqual(self.errors(start_date=None), [])
		self.assertEqual(len(self.errors(start_date=None, workflow_state="Submit to Legal Manager")), 1)

	def test_end_before_start(self):
		self.assertEqual(len(self.errors(end_date="2026-12-31")), 1)

	def test_items_are_required_on_active_and_operations_review(self):
		self.assertEqual(len(self.errors(items=[], workflow_state="Active")), 1)
		self.assertEqual(len(self.errors(items=[], workflow_state="Submit to Operations Admin")), 1)
		self.assertEqual(self.errors(items=[]), [])

	def test_days_off_limits_and_off_type(self):
		self.assertEqual(len(self.errors(contract_items_operation=[self.operations_row(no_of_days_off=7)])), 1)
		self.assertEqual(len(self.errors(contract_items_operation=[self.operations_row(days_off_category="Monthly", no_of_days_off=30)])), 1)
		self.assertEqual(self.errors(contract_items_operation=[self.operations_row(days_off_category="Monthly", no_of_days_off=29)]), [])
		self.assertEqual(len(self.errors(contract_items_operation=[
			self.operations_row(is_daily_operation_handled_by_us="No", off_type="Full Month")
		])), 1)

	def gate(self, bpmn_id, action, **fields):
		doc = fake_doc(**{"name": "K", "client": "C", "project": "P", "start_date": "2027-01-01", "end_date": "2027-12-31",
			"workflow_state": "Draft", "items": [], **fields})
		with patch("frappe.msgprint"):
			result = run("Contract Lifecycle - Validate Contract Data", doc, bpmn_id, {"action": action})
		return result, doc

	def test_the_gate_needs_items_on_activate_but_not_on_review(self):
		result, doc = self.gate("task_validate", "Activate")
		self.assertFalse(result["contract_valid"])
		doc.add_comment.assert_called_once()
		result, doc = self.gate("task_validate", "Submit for Review")
		self.assertTrue(result["contract_valid"])
		doc.add_comment.assert_not_called()

	def test_the_gate_after_finance_needs_items(self):
		result, _ = self.gate("sc_validate_finance", "Approve")
		self.assertFalse(result["contract_valid"])
		result, _ = self.gate("sc_validate_finance", "Approve", items=[frappe._dict(item_code="I")])
		self.assertTrue(result["contract_valid"])


class TestContractsValidateIsAThinTrigger(FrappeTestCase):
	def contract(self, **fields):
		doc = frappe.new_doc("Contracts")
		doc.update({"client": "C", "project": "P", "start_date": "2027-01-01", "end_date": "2027-12-31",
			"contract_termination_decision_period": 3, "contract_end_internal_notification": 1, **fields})
		return doc

	def site_rules(self, name):
		return load(name)

	def test_save_fills_the_decision_and_notification_dates(self):
		doc = self.contract()
		with patch("one_fm.one_fm.processa_rules.site_rules", side_effect=self.site_rules):
			doc.validate()
		self.assertEqual(str(doc.contract_termination_decision_period_date), "2027-09-30")
		self.assertEqual(str(doc.contract_end_internal_notification_date), "2027-08-30")

	def test_the_rules_refuse_the_save(self):
		for fields in ({"project": None}, {"end_date": "2026-01-01"}, {"workflow_state": "Active"},
				{"workflow_state": "Submit to Legal Manager", "start_date": None}):
			with patch("one_fm.one_fm.processa_rules.site_rules", side_effect=self.site_rules):
				with self.assertRaises(frappe.ValidationError, msg=str(fields)):
					self.contract(**fields).validate()

	def test_a_missing_script_refuses_the_save(self):
		with patch("one_fm.one_fm.processa_rules.site_rules", return_value=None):
			with self.assertRaises(frappe.ValidationError):
				self.contract().validate()

	def test_the_moved_lifecycle_code_is_gone(self):
		from one_fm.operations.doctype.contracts import contracts

		for name in ("post_return_comment", "sync_contract_item_prices"):
			self.assertFalse(hasattr(contracts, name), name)
		for name in ("on_update", "before_save", "before_submit", "on_cancel", "sync_item_prices",
				"update_project_start_end_date", "update_contract_dates", "submit_to_operations_admin"):
			self.assertNotIn(name, contracts.Contracts.__dict__, name)


class TestUpdateProjectDates(FrappeTestCase):
	def update(self, current, **fields):
		contract = frappe._dict({"name": "K", "project": "P", "start_date": "2027-01-01", "end_date": "2027-12-31", **fields})
		with patch("frappe.db.get_value", return_value=current), patch("frappe.db.set_value") as set_value, \
				patch("frappe.log_error") as log:
			done = load("Contract Lifecycle - Update Project Dates")["update_project_dates"](contract)
		return done, set_value, log

	def test_writes_the_project_dates_once(self):
		done, set_value, _ = self.update(frappe._dict(expected_start_date=None, expected_end_date=None))
		self.assertTrue(done)
		set_value.assert_called_once_with("Project", "P", {"expected_start_date": getdate("2027-01-01"), "expected_end_date": getdate("2027-12-31")})
		done, set_value, _ = self.update(frappe._dict(expected_start_date="2027-01-01", expected_end_date="2027-12-31"))
		self.assertFalse(done)
		set_value.assert_not_called()

	def test_end_before_start_is_logged_and_skipped(self):
		done, set_value, log = self.update(None, end_date="2026-12-31")
		self.assertFalse(done)
		set_value.assert_not_called()
		log.assert_called_once()

	def test_no_project_does_nothing(self):
		done, set_value, _ = self.update(None, project=None)
		self.assertFalse(done)
		set_value.assert_not_called()


class TestAssignProcessTaskUser(FrappeTestCase):
	def test_each_review_goes_to_its_process_task_user_or_the_role(self):
		for shape, role in (("sc_assign_sales", "Sales Manager"), ("sc_assign_legal", "Legal Manager"),
				("sc_assign_finance", "Finance Manager"), ("sc_assign_ops", "Operation Admin")):
			with patch("frappe.db.get_value", return_value="u@example.com"):
				self.assertEqual(run("Contract Lifecycle - Assign Process Task User", bpmn_id=shape),
					{"assigned_user": "u@example.com", "assigned_role": ""})
			with patch("frappe.db.get_value", return_value=None):
				self.assertEqual(run("Contract Lifecycle - Assign Process Task User", bpmn_id=shape),
					{"assigned_user": "", "assigned_role": role})


class TestPostReturnComment(FrappeTestCase):
	def post(self, reason):
		doc = fake_doc(name="K", return_reason=reason)
		target = frappe._dict(employee_user="legal@example.com", employee_name="Legal Person")
		with patch("frappe.db.get_value", return_value=target), patch("frappe.db.set_value") as set_value:
			run("Contract Creation - Post Return Comment", doc, task_data={"action": "Return to Legal Manager"})
		return doc.add_comment.call_args.args[1], set_value

	def test_the_comment_tags_the_target_user_and_clears_the_reason(self):
		text, set_value = self.post("Wrong <b>dates</b>")
		self.assertIn('data-id="legal@example.com"', text)
		self.assertIn("Wrong &lt;b&gt;dates&lt;/b&gt;", text)
		set_value.assert_called_once_with("Contracts", "K", "return_reason", "", update_modified=False)

	def test_no_reason_gives_the_fallback_text(self):
		text, set_value = self.post("")
		self.assertIn("Return to Legal Manager (no reason given).", text)
		set_value.assert_not_called()


class ContractDoc(frappe._dict):
	"""A _dict whose .items is the child table, as on a Contracts document (not the dict method)."""

	@property
	def items(self):
		return self["items"]


class TestSyncItemPrices(FrappeTestCase):
	def sync(self, existing=None, rate=10):
		doc = ContractDoc(name="K", client="C", currency_="KWD", items=[
			frappe._dict(name="row1", item_code="I", uom="Nos", rate=rate, days_off=0, item_price=None),
		])

		def get_value(doctype, filters, fieldname=None, *args, **kwargs):
			if doctype == "Item Price" and fieldname == "name":
				return existing
			if doctype == "Item Price" and fieldname == "price_list_rate":
				return 10
			return None

		with patch("frappe.get_all", return_value=[]), patch("frappe.db.get_value", side_effect=get_value), \
				patch("one_fm.api.doc_methods.item_price.save_item_price", return_value="IP-1") as save, \
				patch("frappe.db.set_value") as set_value:
			result = run("Contract Lifecycle - Sync Item Prices", doc)
		return result, save, set_value

	def test_creates_the_price_and_links_the_row(self):
		result, save, set_value = self.sync()
		self.assertEqual(save.call_args.args[0]["price_list_rate"], 10)
		set_value.assert_called_once_with("Contract Item", "row1", "item_price", "IP-1", update_modified=False)
		self.assertEqual(result["item_price_sync_failed"], [])

	def test_updates_only_a_changed_rate(self):
		_, save, _ = self.sync(existing="IP-1", rate=12)
		save.assert_called_once_with({"price_list_rate": 12}, "IP-1")
		_, save, _ = self.sync(existing="IP-1", rate=10)
		save.assert_not_called()

	def test_save_item_price_ignores_the_callers_permissions(self):
		from one_fm.api.doc_methods.item_price import save_item_price

		price = MagicMock(name="IP-2")
		price.name = "IP-2"
		with patch("frappe.new_doc", return_value=price):
			self.assertEqual(save_item_price({"item_code": "I"}), "IP-2")
		price.insert.assert_called_once_with(ignore_permissions=True)


class TestCreatePostSchedules(FrappeTestCase):
	def test_queues_the_project_schedules(self):
		with patch("one_fm.operations.doctype.operations_post.operations_post.create_new_schedule_for_project") as create:
			run("Contract Lifecycle - Create Post Schedules", frappe._dict(name="K", project="P"))
		create.assert_called_once_with("P")


class TestRetireContractsWorkflow(FrappeTestCase):
	def test_patch_turns_off_the_workflow_and_the_rules(self):
		from one_fm.patches.v15_0.move_contracts_lifecycle_to_processa import execute

		execute()
		if frappe.db.exists("Workflow", "Contracts"):
			self.assertEqual(frappe.db.get_value("Workflow", "Contracts", "is_active"), 0)
		for rule in ("Assigning Sales Manager", "Assign to Legal Manager", "Assigning Finance Manager", "Assign to Operations Admin"):
			if frappe.db.exists("Assignment Rule", rule):
				self.assertEqual(frappe.db.get_value("Assignment Rule", rule, "disabled"), 1, rule)
		frappe.db.rollback()


from frappe.utils import add_days, nowdate

CASCADE_PROJECT = "Test Cascade Project"
CASCADE_CLIENT = "TEST-CLIENT-CASCADE"
CASCADE_USER = "test_cascade_notify@example.com"


class TestCheckEndDate(FrappeTestCase):
	def check(self, end_date):
		return run("Contract Inactivation - Check End Date", frappe._dict(name="K", end_date=end_date))

	def test_today_and_past_pass_a_future_date_waits_for_the_next_day(self):
		self.assertTrue(self.check(nowdate())["end_date_passed"])
		self.assertTrue(self.check(add_days(nowdate(), -3))["end_date_passed"])
		result = self.check(add_days(nowdate(), 5))
		self.assertFalse(result["end_date_passed"])
		self.assertEqual(result["inactivate_at"], str(getdate(add_days(nowdate(), 6))))


@patch("one_fm.processor.sendemail")
class TestContractInactivationScripts(FrappeTestCase):
	"""The inactivation scripts on real records. The scripts write with db calls, so fixtures are
	inserted raw and removed with a commit."""

	def setUp(self):
		frappe.set_user("Administrator")
		self.cleanup()
		if not frappe.db.exists("Customer", CASCADE_CLIENT):
			frappe.get_doc({
				"doctype": "Customer", "customer_name": CASCADE_CLIENT, "customer_name_in_arabic": CASCADE_CLIENT,
				"customer_group": "Commercial", "territory": "All Territories",
			}).insert(ignore_permissions=True)
		if not frappe.db.exists("User", CASCADE_USER):
			frappe.get_doc({"doctype": "User", "email": CASCADE_USER, "first_name": "Cascade", "send_welcome_email": 0}).insert(
				ignore_permissions=True
			)
		frappe.get_doc({"doctype": "Project", "project_name": CASCADE_PROJECT}).insert(ignore_permissions=True)
		frappe.get_doc({
			"doctype": "Action User", "user": CASCADE_USER, "parent": "Operation Settings",
			"parenttype": "Operation Settings", "parentfield": "contract_inactivation_recipients",
		}).db_insert()

		self.insert("Operations Site", "TCASC Site", status="Active")
		self.insert("Operations Site", "TCASC Site Off", status="Inactive")
		self.insert("Operations Shift", "TCASC Shift", site="TCASC Site", status="Active")
		self.insert("Operations Role", "TCASC Role", shift="TCASC Shift", site="TCASC Site", post_abbrv="TC", status="Active")
		self.insert(
			"Operations Post", "TCASC Post", post_name="TCASC Post", post_template="TCASC Role",
			site_shift="TCASC Shift", site="TCASC Site", status="Active",
			start_date=add_days(nowdate(), -60), end_date=add_days(nowdate(), -30),
		)
		self.contract = self.make_contract()

	def tearDown(self):
		self.cleanup()

	def cleanup(self):
		frappe.db.rollback()
		for doctype in ("Employee Schedule", "Post Schedule", "Operations Post", "Operations Role", "Operations Shift", "Operations Site"):
			frappe.db.delete(doctype, {"project": CASCADE_PROJECT})
		for doctype in ("Employee Schedule", "Post Schedule", "Employee"):
			frappe.db.delete(doctype, {"name": ("like", "TCASC-%")})
		frappe.db.delete("Contract Deactivated Record", {"parent": ("like", f"{CASCADE_CLIENT}-%")})
		frappe.db.delete("Contracts", {"client": CASCADE_CLIENT})
		frappe.db.delete("Project", {"name": CASCADE_PROJECT})
		frappe.db.delete("Action User", {"parent": "Operation Settings", "parentfield": "contract_inactivation_recipients"})
		frappe.db.commit()

	def make_contract(self, **fields):
		with patch("one_fm.one_fm.processa_rules.site_rules", side_effect=load):
			contract = frappe.get_doc({
				"doctype": "Contracts", "client": CASCADE_CLIENT, "project": CASCADE_PROJECT,
				"start_date": add_days(nowdate(), -60), "end_date": add_days(nowdate(), 10), **fields,
			}).insert(ignore_permissions=True)
		contract.db_set("workflow_state", "Active")
		return frappe.get_doc("Contracts", contract.name)

	def insert(self, doctype, name, **fields):
		doc = frappe.get_doc({"doctype": doctype, "name": name, "project": CASCADE_PROJECT, **fields})
		doc.db_insert()
		return doc

	def run_on_contract(self, script_name, task_data=None):
		self.contract = frappe.get_doc("Contracts", self.contract.name)
		with patch("frappe.msgprint"):
			return run(script_name, self.contract, task_data=task_data)

	def status(self, doctype, name):
		return frappe.db.get_value(doctype, name, "status")

	def test_check_active_employees_blocks_an_employee_on_a_site(self, sendemail):
		self.insert("Employee", "TCASC-EMP-1", employee_name="Cascade Guard", status="Active", site="TCASC Site")
		result = self.run_on_contract("Contract Inactivation - Check Active Employees")
		self.assertTrue(result["inactivation_blocked"])
		sendemail.assert_called_once()
		self.assertEqual(sendemail.call_args.kwargs["recipients"], [CASCADE_USER])
		self.assertIn("TCASC-EMP-1", sendemail.call_args.kwargs["content"])

	def test_check_active_employees_blocks_an_employee_on_a_shift(self, sendemail):
		self.insert("Employee", "TCASC-EMP-2", employee_name="Cascade Shift", status="Active", shift="TCASC Shift")
		self.assertTrue(self.run_on_contract("Contract Inactivation - Check Active Employees")["inactivation_blocked"])

	def test_check_active_employees_blocks_a_shared_project(self, sendemail):
		other = self.make_contract(start_date=add_days(nowdate(), -5), end_date=add_days(nowdate(), 30))
		result = self.run_on_contract("Contract Inactivation - Check Active Employees")
		self.assertTrue(result["inactivation_blocked"])
		self.assertIn(other.name, sendemail.call_args.kwargs["content"])

	def test_check_active_employees_passes_a_clear_project(self, sendemail):
		self.assertFalse(self.run_on_contract("Contract Inactivation - Check Active Employees")["inactivation_blocked"])
		sendemail.assert_not_called()

	def test_deactivate_records_each_row_once_and_restore_brings_back_only_those(self, sendemail):
		self.run_on_contract("Contract Inactivation - Deactivate Operations")
		self.run_on_contract("Contract Inactivation - Deactivate Operations")

		project = frappe.db.get_value("Project", CASCADE_PROJECT, ["status", "percent_complete_method"], as_dict=True)
		self.assertEqual((project.status, project.percent_complete_method), ("Completed", "Manual"))
		rows = [d.reference_name for d in frappe.get_doc("Contracts", self.contract.name).deactivated_records]
		self.assertEqual(sorted(rows), sorted([CASCADE_PROJECT, "TCASC Site", "TCASC Shift", "TCASC Role", "TCASC Post"]))
		for doctype, name in (("Operations Site", "TCASC Site"), ("Operations Post", "TCASC Post")):
			self.assertEqual(self.status(doctype, name), "Inactive", doctype)

		result = self.run_on_contract("Contract Lifecycle - Restore Operations")
		self.assertEqual(result["operations_restored"], 5)
		self.assertEqual(frappe.db.get_value("Project", CASCADE_PROJECT, "status"), "Open")
		for doctype, name in (("Operations Site", "TCASC Site"), ("Operations Shift", "TCASC Shift"),
				("Operations Role", "TCASC Role"), ("Operations Post", "TCASC Post")):
			self.assertEqual(self.status(doctype, name), "Active", doctype)
		self.assertEqual(self.status("Operations Site", "TCASC Site Off"), "Inactive")
		self.assertEqual(
			str(frappe.db.get_value("Operations Post", "TCASC Post", "end_date")), str(self.contract.end_date)
		)
		self.assertEqual(self.run_on_contract("Contract Lifecycle - Restore Operations")["operations_restored"], 0)

	def test_send_inactivation_email_lists_what_was_switched_off(self, sendemail):
		self.run_on_contract("Contract Inactivation - Deactivate Operations")
		self.run_on_contract("Contract Inactivation - Send Inactivation Email")
		sendemail.assert_called_once()
		self.assertEqual(sendemail.call_args.kwargs["recipients"], [CASCADE_USER])
		self.assertIn("TCASC Post", sendemail.call_args.kwargs["content"])

	def test_send_inactivation_email_without_recipients_logs_the_skip(self, sendemail):
		frappe.db.delete("Action User", {"parent": "Operation Settings", "parentfield": "contract_inactivation_recipients"})
		with patch("frappe.log_error") as log:
			self.run_on_contract("Contract Inactivation - Send Inactivation Email")
		sendemail.assert_not_called()
		log.assert_called_once()

	def test_cancel_future_post_schedules_keeps_today_and_the_past(self, sendemail):
		dates = {"past": add_days(nowdate(), -1), "today": nowdate(), "tomorrow": add_days(nowdate(), 1)}
		for key, date in dates.items():
			self.insert("Employee Schedule", f"TCASC-ES-{key}", employee="TCASC-EMP-X", shift="TCASC Shift", date=date)
			self.insert("Post Schedule", f"TCASC-PS-{key}", post="TCASC Post", date=date)
		frappe.get_doc({"doctype": "Employee Schedule", "name": "TCASC-ES-shift", "shift": "TCASC Shift", "date": dates["tomorrow"]}).db_insert()

		self.run_on_contract("Contract Inactivation - Cancel Future Post Schedules")

		self.assertTrue(frappe.db.exists("Employee Schedule", "TCASC-ES-past"))
		self.assertTrue(frappe.db.exists("Employee Schedule", "TCASC-ES-today"))
		self.assertFalse(frappe.db.exists("Employee Schedule", "TCASC-ES-tomorrow"))
		self.assertFalse(frappe.db.exists("Employee Schedule", "TCASC-ES-shift"))
		self.assertTrue(frappe.db.exists("Post Schedule", "TCASC-PS-today"))
		self.assertFalse(frappe.db.exists("Post Schedule", "TCASC-PS-tomorrow"))

	def test_apply_end_date_then_update_project_dates_moves_the_project_end(self, sendemail):
		end_date = add_days(nowdate(), 3)
		self.run_on_contract("Contract Inactivation - Apply End Date", {"inactivation_end_date": end_date})
		self.run_on_contract("Contract Lifecycle - Update Project Dates")
		self.assertEqual(str(frappe.db.get_value("Contracts", self.contract.name, "end_date")), end_date)
		self.assertEqual(str(frappe.db.get_value("Project", CASCADE_PROJECT, "expected_end_date")), end_date)


class TestRequestInactivation(FrappeTestCase):
	def test_starts_one_instance_per_due_contract_and_logs_a_failure(self):
		def start(name, process_id, initial_data):
			if name == "K2":
				raise frappe.ValidationError("open instance")

		with patch("frappe.get_all", return_value=["K1", "K2", "K3"]) as get_all, \
				patch("one_fm.operations.doctype.contracts.contracts.start_contract_process", side_effect=start) as started, \
				patch("frappe.log_error") as log:
			result = run("Contract Auto-Deactivation - Request Inactivation")
		self.assertEqual(get_all.call_args.kwargs["filters"]["workflow_state"], "Active")
		self.assertEqual(result, {"started": ["K1", "K3"], "skipped": ["K2"]})
		started.assert_any_call("K1", "contract_inactivation_lifecycle_8a817c25", {"trigger_type": "auto"})
		log.assert_called_once()


class TestStartContractInactivation(FrappeTestCase):
	def start(self, writable=True, open_instance=False, model="Contract Inactivation Lifecycle - v1"):
		from one_fm.operations.doctype.contracts.contracts import start_contract_inactivation

		contract = MagicMock()
		if not writable:
			contract.check_permission.side_effect = frappe.PermissionError
		with patch("frappe.get_doc", return_value=contract), patch("frappe.db.get_value", return_value=model), \
				patch("frappe.db.exists", return_value=open_instance), \
				patch("processa.api.instances.start_process", return_value={"name": "I-1"}) as start_process:
			result = start_contract_inactivation("K", "2027-01-31")
		return result, start_process

	def test_refused_without_write_permission(self):
		with self.assertRaises(frappe.PermissionError):
			self.start(writable=False)

	def test_refused_with_an_open_instance_or_no_model(self):
		with self.assertRaises(frappe.ValidationError):
			self.start(open_instance=True)
		with self.assertRaises(frappe.ValidationError):
			self.start(model=None)

	def test_starts_the_manual_path(self):
		result, start_process = self.start()
		self.assertEqual(result, {"name": "I-1"})
		model, doctype, name, data = start_process.call_args.args
		self.assertEqual((model, doctype, name), ("Contract Inactivation Lifecycle - v1", "Contracts", "K"))
		self.assertEqual(frappe.parse_json(data), {"trigger_type": "manual", "inactivation_end_date": "2027-01-31"})

	def test_the_moved_inactivation_code_is_gone(self):
		from one_fm.operations.doctype.contracts import contracts

		for name in ("set_contract_inactive", "auto_deactivate_contracts", "notify_deactivation_blocked",
				"purge_future_schedules", "rebuild_post_schedules", "ContractDeactivationBlocked", "CASCADE_DOCTYPES"):
			self.assertFalse(hasattr(contracts, name), name)


DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def operations_row(name, specific=1, **days):
	return frappe._dict({"name": name, "item_code": "I", "select_specific_days": specific, **{d: days.get(d, 1) for d in DAYS}})


class TestRecordModificationRequest(FrappeTestCase):
	def test_first_run_records_the_requester_and_the_operating_days(self):
		doc = frappe._dict(name="K", contract_items_operation=[operations_row("r1", tuesday=0), operations_row("r2", specific=0)])
		result = run("Contract Modification - Record Request", doc)
		self.assertEqual(result["requester"], frappe.session.user)
		self.assertEqual(result["assigned_user"], frappe.session.user)
		self.assertEqual(result["assigned_role"], "")
		self.assertEqual(result["operating_days_before"], {"r1": [1, 0, 1, 1, 1, 1, 1], "r2": None})

	def test_a_second_run_keeps_both_and_gives_the_task_back(self):
		task_data = {"requester": "sales@example.com", "operating_days_before": {"r1": [1] * 7}}
		result = run("Contract Modification - Record Request", frappe._dict(name="K", contract_items_operation=[]), task_data=task_data)
		self.assertEqual(result["assigned_user"], "sales@example.com")
		self.assertNotIn("operating_days_before", result)


class TestCancelUnselectedDaySchedules(FrappeTestCase):
	def cancel(self, rows, before):
		today = getdate()
		monday = add_days(today, (7 - today.weekday()) % 7 or 7)
		schedules = [frappe._dict(name="PS-MON", date=monday), frappe._dict(name="PS-TUE", date=add_days(monday, 1))]

		def get_all(doctype, *args, **kwargs):
			return {"Operations Role": ["R"], "Operations Post": ["P"], "Post Schedule": schedules}[doctype]

		with patch("frappe.get_all", side_effect=get_all), patch("frappe.db.sql") as update:
			result = run("Contract Modification - Cancel Unselected Day Schedules",
				frappe._dict(name="K", project="P", contract_items_operation=rows), task_data={"operating_days_before": before})
		return result["post_schedules_cancelled"], update

	def test_unticking_monday_cancels_only_monday_schedules(self):
		cancelled, update = self.cancel([operations_row("r1", monday=0)], {"r1": [1] * 7})
		self.assertEqual(cancelled, 1)
		update.assert_called_once()

	def test_rows_without_specific_days_before_are_left_alone(self):
		cancelled, update = self.cancel([operations_row("r1", monday=0)], {"r1": None})
		self.assertEqual(cancelled, 0)
		update.assert_not_called()
		cancelled, _ = self.cancel([operations_row("r1")], {"r1": [1] * 7})
		self.assertEqual(cancelled, 0)


class TestStartContractModification(FrappeTestCase):
	def start(self, writable=True, open_instance=False):
		from one_fm.operations.doctype.contracts.contracts import start_contract_modification

		contract = MagicMock()
		if not writable:
			contract.check_permission.side_effect = frappe.PermissionError
		with patch("frappe.get_doc", return_value=contract), \
				patch("frappe.db.get_value", return_value="Contract Modification Lifecycle - v1") as get_value, \
				patch("frappe.db.exists", return_value=open_instance), \
				patch("processa.api.instances.start_process", return_value={"name": "I-1"}) as start_process:
			start_contract_modification("K")
		return get_value, start_process

	def test_refused_without_write_permission_or_with_an_open_instance(self):
		with self.assertRaises(frappe.PermissionError):
			self.start(writable=False)
		with self.assertRaises(frappe.ValidationError):
			self.start(open_instance=True)

	def test_starts_the_modification_model(self):
		get_value, start_process = self.start()
		self.assertEqual(get_value.call_args.args[1]["process_id"], "contract_modification_lifecycle_94d3deeb")
		start_process.assert_called_once_with("Contract Modification Lifecycle - v1", "Contracts", "K", None)

	def test_cancel_unselected_day_schedules_left_python(self):
		from one_fm.operations.doctype.contracts import contracts

		self.assertFalse(hasattr(contracts, "cancel_unselected_day_schedules"))


AUTO_RENEWAL = "Renew Due Auto-renewal Contracts"


class TestRenewDueAutoRenewalContracts(FrappeTestCase):
	def test_the_new_period_follows_the_end_date_with_the_same_length(self):
		renewal_period = load(AUTO_RENEWAL)["renewal_period"]
		self.assertEqual(renewal_period("2025-10-01", "2026-09-30"), (getdate("2026-10-01"), getdate("2027-09-30")))
		start, end = renewal_period("2020-01-01", "2025-12-31")
		self.assertEqual((str(start), str(end)), ("2026-01-01", "2032-01-01"))  # 2191 days, as before; leap days move the end

	def test_due_contracts_are_active_auto_renewal_due_on_the_end_or_decision_date(self):
		with patch("frappe.get_all", return_value=["K"]) as get_all:
			self.assertEqual(load(AUTO_RENEWAL)["due_contracts"]("2026-12-10"), ["K"])
		kwargs = get_all.call_args.kwargs
		self.assertEqual(kwargs["filters"], {"workflow_state": "Active", "is_auto_renewal": 1})
		self.assertEqual(kwargs["or_filters"], {"end_date": "2026-12-10", "contract_termination_decision_period_date": "2026-12-10"})

	def test_a_failing_contract_is_logged_rolled_back_and_the_rest_renewed(self):
		rules = load(AUTO_RENEWAL)

		def renew(name):
			if name == "K1":
				raise frappe.ValidationError("bad contract")
			return frappe._dict(name=name), "2026-01-01", "2026-12-31"

		rules.update({
			"due_contracts": lambda today: ["K1", "K2"], "renew_contract": renew,
			"queue_extend_contract_schedules": MagicMock(), "send_renewal_confirmation": MagicMock(),
		})
		result = {}
		with patch("frappe.db.commit"), patch("frappe.db.rollback") as rollback, patch("frappe.log_error") as log:
			rules["renew_due_contracts"](result)
		self.assertEqual(result, {"renewed": ["K2"], "failed": ["K1"]})
		rollback.assert_called_once()
		log.assert_called_once()
		rules["queue_extend_contract_schedules"].assert_called_once_with("K2", "2026-01-01", "2026-12-31")

	def renew(self, update_project_rules):
		contract = MagicMock(start_date="2026-01-01", end_date="2026-12-31")
		with patch("frappe.get_doc", return_value=contract), \
				patch("one_fm.one_fm.processa_rules.site_rules", return_value=update_project_rules):
			load(AUTO_RENEWAL)["renew_contract"]("K")
		return contract

	def test_renew_contract_archives_the_old_dates_and_moves_the_project_dates(self):
		update = MagicMock()
		contract = self.renew({"update_project_dates": update})
		contract.append.assert_called_once_with("contract_date", {"contract_start_date": "2026-01-01", "contract_end_date": "2026-12-31"})
		self.assertEqual((str(contract.start_date), str(contract.end_date)), ("2027-01-01", "2027-12-31"))
		contract.save.assert_called_once()
		update.assert_called_once_with(contract)

	def test_renew_contract_stops_when_update_project_dates_is_missing(self):
		with self.assertRaises(frappe.ValidationError):
			self.renew(None)

	def test_copy_employee_schedules_moves_rows_forward_inside_the_new_period(self):
		rows = [
			frappe._dict(employee="E1", date=getdate("2026-03-01")),
			frappe._dict(employee="E2", date=getdate("2026-03-01")),
			frappe._dict(employee="E3", date=getdate("2026-12-31")),
		]
		inserted = []

		def get_doc(row):
			inserted.append(dict(row))
			return MagicMock()

		with patch("frappe.db.sql", return_value=rows), patch("frappe.db.commit"), \
				patch("frappe.db.exists", side_effect=lambda dt, f: f["employee"] == "E2"), \
				patch("frappe.get_doc", side_effect=get_doc):
			load(AUTO_RENEWAL)["copy_employee_schedules"]("P", "2026-01-01", "2026-12-31", "2027-01-01", "2027-06-30")
		self.assertEqual([(r["employee"], str(r["date"])) for r in inserted], [("E1", "2027-03-01")])
		self.assertEqual(inserted[0]["doctype"], "Employee Schedule")

	def test_extend_contract_schedules_builds_posts_and_copies_employees_on_request(self):
		rules = load(AUTO_RENEWAL)
		rules["copy_employee_schedules"] = MagicMock()
		renewed = frappe._dict(project="P", start_date="2027-01-01", end_date="2027-12-31")
		with patch("frappe.db.get_value", return_value=renewed), \
				patch("one_fm.operations.doctype.operations_post.operations_post.create_new_schedule_for_project") as create:
			rules["extend_contract_schedules"]("K", "2026-01-01", "2026-12-31", copy_employees=False)
			rules["copy_employee_schedules"].assert_not_called()
			rules["extend_contract_schedules"]("K", "2026-01-01", "2026-12-31")
		self.assertEqual(create.call_count, 2)
		rules["copy_employee_schedules"].assert_called_once_with("P", "2026-01-01", "2026-12-31", "2027-01-01", "2027-12-31")

	def test_the_map_pass_only_queues_and_site_rules_run_nothing(self):
		with patch("frappe.enqueue") as enqueue, patch("frappe.get_all") as get_all:
			result = run(AUTO_RENEWAL, bpmn_id="sc_renew")
			load(AUTO_RENEWAL)
		self.assertEqual(result, {"queued": True})
		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.args[0], "one_fm.grd.processa.run_server_script_in_background")
		get_all.assert_not_called()

	def test_the_renewal_jobs_left_python(self):
		from one_fm.operations.doctype.contracts import contracts

		for name in ("auto_renew_contracts", "renew_contracts_by_termination_date", "prepare_employee_schedules"):
			self.assertFalse(hasattr(contracts, name), name)


class TestValidateContractRenewalDates(FrappeTestCase):
	def validate(self, start="2027-01-01", end="2027-12-31", state="Inactive", overlapping=()):
		timeline = MagicMock()
		with patch("frappe.get_all", return_value=list(overlapping)), patch("frappe.msgprint") as msgprint, \
				patch("frappe.get_doc", return_value=timeline):
			result = run("Validate Contract Renewal Dates", frappe._dict(name="K", project="P", workflow_state=state),
				task_data={"renewal_start_date": start, "renewal_end_date": end, "renewal_requested_by": "s@example.com"})
		return result["renewal_dates_valid"], msgprint, timeline

	def test_refused_requests(self):
		for kwargs in ({"start": None}, {"end": "2026-12-31"}, {"state": "Draft"}, {"overlapping": ["K-OTHER"]}):
			valid, msgprint, timeline = self.validate(**kwargs)
			self.assertFalse(valid, kwargs)
			msgprint.assert_called_once()
			timeline.add_comment.assert_not_called()

	def test_a_valid_request_is_written_to_the_timeline(self):
		valid, msgprint, timeline = self.validate(state="Active")
		self.assertTrue(valid)
		msgprint.assert_not_called()
		timeline.add_comment.assert_called_once()

	def test_only_an_inactive_contract_goes_to_reactivation(self):
		for state, inactive in (("Inactive", True), ("Active", False)):
			with patch("frappe.get_all", return_value=[]), patch("frappe.msgprint"), patch("frappe.get_doc"):
				result = run("Validate Contract Renewal Dates", frappe._dict(name="K", project="P", workflow_state=state),
					task_data={"renewal_start_date": "2027-01-01", "renewal_end_date": "2027-12-31"})
			self.assertEqual(result["contract_inactive"], inactive, state)


class TestSendForReactivationApproval(FrappeTestCase):
	"""An Inactive contract gets its new dates and goes back through the Contract Creation approvals."""

	def send(self, start="2027-01-01", end="2027-12-31"):
		contract = MagicMock(start_date="2026-01-01", end_date="2026-12-31", duration="1 year", duration_in_days="365")
		row = MagicMock()
		contract.append.return_value = row
		starter = MagicMock(return_value={"instance": "BPMN-CREATE"})
		with patch("frappe.get_doc", return_value=contract), patch("frappe.db.set_value") as set_value, \
				patch("one_fm.operations.doctype.contracts.contracts.start_contract_process", starter):
			result = run("Contract Renewal - Send for Reactivation Approval", frappe._dict(name="K"),
				task_data={"renewal_start_date": start, "renewal_end_date": end, "renewal_requested_by": "s@example.com"})
		return result, contract, row, set_value, starter

	def test_new_dates_then_the_creation_approvals(self):
		result, contract, row, set_value, starter = self.send()
		contract.append.assert_called_once_with("contract_date", {"contract_start_date": "2026-01-01", "contract_end_date": "2026-12-31"})
		row.db_insert.assert_called_once()
		contract.save.assert_not_called()
		contract.calculate_contract_duration.assert_called_once()
		fields = set_value.call_args[0][2]
		self.assertEqual((str(fields["start_date"]), str(fields["end_date"])), ("2027-01-01", "2027-12-31"))
		starter.assert_called_once_with("K", "contract_creation_lifecycle_c11b5e6c", {"reactivation_requested_by": "s@example.com"})
		self.assertEqual(result["reactivation_process"], "BPMN-CREATE")

	def test_a_retry_with_the_same_dates_writes_nothing(self):
		_result, contract, _row, set_value, starter = self.send("2026-01-01", "2026-12-31")
		contract.append.assert_not_called()
		set_value.assert_not_called()
		starter.assert_called_once()


class TestAssignContractRenewalStep(FrappeTestCase):
	def test_each_step_goes_to_its_role(self):
		for shape, role in (("as_finance_approve", "Finance Manager"), ("as_legal_review", "Legal Manager"),
				("as_finance_review", "Finance Manager"), ("as_operations_review", "Operation Admin")):
			self.assertEqual(run("Assign Contract Renewal Step", bpmn_id=shape), {"assigned_user": "", "assigned_role": role})


class TestApplyContractRenewalDates(FrappeTestCase):
	def apply(self, start_date, end_date):
		contract = MagicMock(start_date=start_date, end_date=end_date)
		with patch("frappe.get_doc", return_value=contract):
			result = run("Apply Contract Renewal Dates", frappe._dict(name="K"),
				task_data={"renewal_start_date": "2027-01-01", "renewal_end_date": "2027-12-31"})
		return contract, result

	def test_keeps_the_old_dates_as_a_row_and_saves_the_new_ones(self):
		contract, result = self.apply("2026-01-01", "2026-12-31")
		contract.append.assert_called_once_with("contract_date", {"contract_start_date": "2026-01-01", "contract_end_date": "2026-12-31"})
		self.assertEqual((str(contract.start_date), str(contract.end_date)), ("2027-01-01", "2027-12-31"))
		contract.save.assert_called_once()
		self.assertEqual((result["renewal_old_start_date"], result["renewal_old_end_date"]), ("2026-01-01", "2026-12-31"))

	def test_a_second_run_changes_nothing(self):
		contract, result = self.apply("2027-01-01", "2027-12-31")
		contract.append.assert_not_called()
		contract.save.assert_not_called()
		self.assertEqual(result, {})


class TestExtendContractRenewalSchedules(FrappeTestCase):
	def extend(self, script_exists):
		with patch("frappe.db.exists", return_value=script_exists), patch("frappe.enqueue") as enqueue:
			run("Extend Contract Renewal Schedules", frappe._dict(name="K"),
				task_data={"renewal_old_start_date": "2026-01-01", "renewal_old_end_date": "2026-12-31"})
		return enqueue

	def test_stops_when_the_auto_renewal_script_is_missing(self):
		with self.assertRaises(frappe.ValidationError):
			self.extend(False)

	def test_queues_the_shared_rule_without_employee_schedules(self):
		enqueue = self.extend(True)
		self.assertEqual(enqueue.call_args.args[0], "one_fm.one_fm.processa_rules.run_rule")
		kwargs = enqueue.call_args.kwargs
		self.assertEqual((kwargs["script_name"], kwargs["function"]), ("Renew Due Auto-renewal Contracts", "extend_contract_schedules"))
		self.assertEqual((kwargs["contract"], kwargs["copy_employees"]), ("K", False))


class TestSendContractRenewalReminders(FrappeTestCase):
	def send(self, users, contracts, cc=(), fail=()):
		rules = load("Send Contract Renewal Reminders")
		rules["notification_cc"] = lambda: list(cc)

		def get_all(doctype, *args, **kwargs):
			return users if doctype == "Action User" else contracts

		def sendemail(**kwargs):
			if any(name in kwargs["subject"] for name in fail):
				raise Exception("SMTP")

		with patch("frappe.get_all", side_effect=get_all), patch("frappe.render_template", return_value="body"), \
				patch("one_fm.utils.get_field_with_label", return_value=""), \
				patch("one_fm.processor.sendemail", side_effect=sendemail) as mail, patch("frappe.log_error") as log:
			sent = rules["send_contract_reminders"]()
		return sent, mail, log

	def contract(self, name):
		return frappe._dict(name=name, client="C", start_date="2026-01-01", end_date="2026-12-31", contract=None)

	def test_one_email_per_contract_with_the_other_users_and_the_cc_field_in_cc(self):
		sent, mail, _ = self.send(["a@example.com", "b@example.com"], [self.contract("K1"), self.contract("K2")], cc=["finance@example.com"])
		self.assertEqual(sent, ["K1", "K2"])
		self.assertEqual(mail.call_count, 2)
		kwargs = mail.call_args.kwargs
		self.assertEqual(len(kwargs["recipients"]), 1)
		self.assertEqual(set(kwargs["recipients"] + kwargs["cc"]), {"a@example.com", "b@example.com", "finance@example.com"})
		self.assertIn("K2", kwargs["subject"])

	def test_nothing_is_sent_without_users(self):
		sent, mail, _ = self.send([], [self.contract("K1")])
		self.assertEqual(sent, [])
		mail.assert_not_called()

	def test_a_failing_contract_is_logged_and_the_rest_are_sent(self):
		sent, mail, log = self.send(["a@example.com"], [self.contract("K1"), self.contract("K2")], fail=("K1",))
		self.assertEqual(sent, ["K2"])
		log.assert_called_once()

	def test_notification_cc_splits_the_setting(self):
		with patch("frappe.db.get_single_value", return_value="x@example.com; y@example.com\nx@example.com"), \
				patch("frappe.get_meta", return_value=MagicMock(has_field=MagicMock(return_value=True))):
			self.assertEqual(load("Send Contract Renewal Reminders")["notification_cc"](), ["x@example.com", "y@example.com"])
