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
	"Apply End Date": """# Contract Inactivation Lifecycle. A manual start carries the end date the user chose in
# inactivation_end_date: it becomes the contract's Contract End Date and Auto Renewal is switched off.
# A scheduled start already has its end date, so nothing is applied. The contract is saved so the
# Project's dates follow (Update Project Dates is the next task).
end_date = task_data.get("inactivation_end_date")
if task_data.get("trigger_type") == "manual" and end_date:
	contract = frappe.get_doc("Contracts", doc.name)
	contract.end_date = frappe.utils.getdate(end_date)
	contract.is_auto_renewal = 0
	contract.flags.ignore_validate = True
	contract.save()
	result["end_date"] = str(contract.end_date)
""",
	"Check End Date": """# Contract Inactivation Lifecycle. end_date_passed is True when the Contract End Date is today or
# earlier: the contract goes on to be inactivated now. For a future end date it is False and
# inactivate_at is the day after the end date, which the map's timer waits for.
end_date = frappe.utils.getdate(frappe.db.get_value("Contracts", doc.name, "end_date"))
if end_date <= frappe.utils.getdate():
	result["end_date_passed"] = True
else:
	result["end_date_passed"] = False
	result["inactivate_at"] = str(frappe.utils.add_days(end_date, 1))
""",
	"Check Active Employees": """# Contract Inactivation Lifecycle guard. blocked is True when another Active contract is on the
# same Project, or an Active employee is still on one of the Project's Sites or Shifts. A blocked
# contract sends one email with the reasons to the inactivation recipients (Operation Settings plus
# the contract's notification members, Administrator excluded). blocked is False when the project is clear.
def get_recipients(contract):
	users = [d.user for d in frappe.get_single("Operation Settings").contract_inactivation_recipients]
	users += [d.user for d in contract.notification_members]
	return list(dict.fromkeys(u for u in users if u and u != "Administrator"))


contract = frappe.get_doc("Contracts", doc.name)
reasons = []
other_contract = frappe.db.exists(
	"Contracts",
	{"project": contract.project, "workflow_state": "Active", "name": ["!=", contract.name]},
)
if other_contract:
	reasons.append(
		frappe._("Contract {0} cannot be set to Inactive: Project {1} is also used by the Active contract {2}.").format(
			contract.name, contract.project, other_contract
		)
	)

sites = frappe.get_all("Operations Site", filters={"project": contract.project}, pluck="name")
shifts = frappe.get_all("Operations Shift", filters={"project": contract.project}, pluck="name")
employees = {}
if sites:
	for row in frappe.get_all("Employee", filters={"status": "Active", "site": ["in", sites]}, fields=["name", "employee_name"]):
		employees[row.name] = row
if shifts:
	for row in frappe.get_all("Employee", filters={"status": "Active", "shift": ["in", shifts]}, fields=["name", "employee_name"]):
		employees[row.name] = row
if employees:
	message = frappe._("Contract {0} cannot be set to Inactive: {1} Active employee(s) are still on its Sites or Shifts. Reassign or off-board them first:").format(
		contract.name, len(employees)
	)
	for row in employees.values():
		message += "<br/><a href='/app/employee/{0}'>{0}: {1}</a>".format(row.name, row.employee_name)
	reasons.append(message)

result["blocked"] = bool(reasons)
if reasons:
	result["block_reason"] = "<br/>".join(reasons)
	recipients = get_recipients(contract)
	if recipients:
		sendemail = frappe.get_attr("one_fm.processor.sendemail")
		sendemail(
			recipients=recipients,
			subject=frappe._("Contract {0} could not be set to Inactive").format(contract.name),
			content=result["block_reason"],
			reference_doctype="Contracts",
			reference_name=contract.name,
		)
""",
	"Deactivate Operations": """# Contract Inactivation Lifecycle. Switches off the contract's Project (Open becomes Completed, with
# Manual progress so task progress cannot flip it back) and its Active Sites, Shifts, Roles and Posts.
# Each switched-off row is recorded once on the contract (Contract Deactivated Record) so Restore
# Operations brings back exactly these. Only rows still on and Open are touched, so a second run adds nothing.
contract = frappe.get_doc("Contracts", doc.name)


def record(doctype, name, previous_value=None):
	contract.append("deactivated_records", {
		"reference_doctype": doctype,
		"reference_name": name,
		"previous_value": previous_value,
		"deactivated_on": frappe.utils.today(),
	}).db_insert()


project = frappe.db.get_value("Project", contract.project, ["status", "percent_complete_method"], as_dict=True)
if project and project.status == "Open":
	record("Project", contract.project, frappe.as_json(project))
	frappe.db.set_value("Project", contract.project, {"status": "Completed", "percent_complete_method": "Manual"})

switched_off = 0
for doctype in ("Operations Site", "Operations Shift", "Operations Role", "Operations Post"):
	fields = ["name"]
	if doctype == "Operations Post":
		fields += ["start_date", "end_date"]
	rows = frappe.get_all(doctype, filters={"project": contract.project, "status": "Active"}, fields=fields)
	if not rows:
		continue
	for row in rows:
		previous = None
		if doctype == "Operations Post":
			previous = frappe.as_json({"start_date": str(row.start_date or ""), "end_date": str(row.end_date or "")})
		record(doctype, row.name, previous)
	frappe.db.set_value(doctype, {"name": ["in", [row.name for row in rows]]}, "status", "Inactive", update_modified=False)
	switched_off += len(rows)
result["switched_off"] = switched_off
""",
	"Send Inactivation Email": """# Contract Inactivation Lifecycle. Emails the inactivation recipients (Operation Settings plus the
# contract's notification members, Administrator excluded) that the contract is Inactive, listing what
# Deactivate Operations switched off. With no recipient configured nothing is sent and the skip is logged.
contract = frappe.get_doc("Contracts", doc.name)
users = [d.user for d in frappe.get_single("Operation Settings").contract_inactivation_recipients]
users += [d.user for d in contract.notification_members]
recipients = list(dict.fromkeys(u for u in users if u and u != "Administrator"))

if not recipients:
	frappe.log_error(
		message=frappe._("No notification members configured for contract {0}. Inactivation email was not sent.").format(contract.name),
		title=frappe._("Contract Inactivation Email Skipped"),
	)
	result["email_sent"] = False
else:
	context = {
		"contract_id": contract.name,
		"client_name": frappe.db.get_value("Customer", contract.client, "customer_name") or contract.client,
		"end_date": frappe.utils.formatdate(contract.end_date),
		"link": frappe.utils.get_url_to_form("Contracts", contract.name),
		"switched_off": {},
	}
	for row in contract.deactivated_records:
		if not row.restored_on:
			context["switched_off"].setdefault(row.reference_doctype, []).append(row.reference_name)
	sendemail = frappe.get_attr("one_fm.processor.sendemail")
	sendemail(
		recipients=recipients,
		subject=frappe._("Contract Inactivation Notification — {0}").format(contract.name),
		content=frappe.render_template("one_fm/templates/emails/contract_inactivation.html", context=context),
		reference_doctype="Contracts",
		reference_name=contract.name,
	)
	result["email_sent"] = True
""",
	"Cancel Future Post Schedules": """# Contract Inactivation Lifecycle. Deletes the Employee Schedules and Post Schedules of the contract's
# Project from tomorrow on (Employee Schedules also by the Project's Shifts). Today and the past stay.
project = frappe.db.get_value("Contracts", doc.name, "project")
if project:
	tomorrow = frappe.utils.add_days(frappe.utils.today(), 1)
	shifts = frappe.get_all("Operations Shift", filters={"project": project}, pluck="name")
	frappe.db.delete("Employee Schedule", {"project": project, "date": [">=", tomorrow]})
	if shifts:
		frappe.db.delete("Employee Schedule", {"shift": ["in", shifts], "date": [">=", tomorrow]})
	frappe.db.delete("Post Schedule", {"project": project, "date": [">=", tomorrow]})
""",
	"Request Inactivation": """# Contract Inactivation Lifecycle, started by the map's timer. Starts one Contract Inactivation
# Lifecycle instance for every Active contract whose end date is before today. A contract that already
# has an open instance is skipped. A contract that fails to start is logged and undone to its own
# savepoint, and the rest still start.
PROCESS_ID = "contract_inactivation_lifecycle"
CLOSED_STATUSES = ["Completed", "Cancelled", "Terminated", "Errored"]
started, failed, skipped = [], [], []
model = frappe.db.get_value("BPMN Process Model", {"process_id": PROCESS_ID, "is_active": 1}, "name")
if not model:
	frappe.throw(frappe._("No active process model found for {0}.").format(PROCESS_ID))
start_contract_process = frappe.get_attr("one_fm.operations.doctype.contracts.contracts.start_contract_process")

for name in frappe.get_all(
	"Contracts",
	filters={"workflow_state": "Active", "end_date": ["<", frappe.utils.today()]},
	pluck="name",
	order_by="name",
):
	if frappe.db.exists(
		"BPMN Process Instance",
		{"context_doctype": "Contracts", "context_docname": name, "process_model": model, "status": ["not in", CLOSED_STATUSES]},
	):
		skipped.append(name)
		continue
	frappe.db.savepoint("request_inactivation")
	try:
		start_contract_process(name, PROCESS_ID, {"trigger_type": "scheduled"})
		started.append(name)
	except Exception:
		frappe.db.rollback(save_point="request_inactivation")
		failed.append(name)
		frappe.log_error(title="Contract Inactivation: " + name, message=frappe.get_traceback())

result["started"] = started
result["failed"] = failed
result["skipped"] = skipped
""",
	"Restore Operations": """# Contract Inactivation Lifecycle, when a contract goes back to Active. Restores, top-down, only what
# Deactivate Operations recorded and has not been restored: the Project's saved status and progress
# method, then Sites, Shifts, Roles and Posts. Each Post's window is reset to start today (or the contract
# start, if later) and end on the contract's End Date, and its Post Schedules are rebuilt. The restored
# rows are marked restored_on so a second run does nothing.
contract = frappe.get_doc("Contracts", doc.name)
today = frappe.utils.today()
pending = [d for d in contract.deactivated_records if not d.restored_on]

if pending:
	for row in pending:
		if row.reference_doctype == "Project":
			frappe.db.set_value("Project", row.reference_name, frappe.parse_json(row.previous_value))

	posts = []
	for doctype in ("Operations Site", "Operations Shift", "Operations Role", "Operations Post"):
		names = [row.reference_name for row in pending if row.reference_doctype == doctype]
		if not names:
			continue
		values = {"status": "Active"}
		if doctype == "Operations Post":
			start = frappe.utils.getdate(today)
			if contract.start_date and frappe.utils.getdate(contract.start_date) > start:
				start = frappe.utils.getdate(contract.start_date)
			values["start_date"] = start
			values["end_date"] = contract.end_date
			posts = names
		frappe.db.set_value(doctype, {"name": ["in", names]}, values, update_modified=False)

	frappe.db.set_value(
		"Contract Deactivated Record", {"name": ["in", [row.name for row in pending]]}, "restored_on", today, update_modified=False
	)

	if posts:
		build_schedules = frappe.get_attr("one_fm.operations.doctype.operations_post.operations_post.create_post_schedule_for_operations_post")
		for post in posts:
			build_schedules(frappe.get_doc("Operations Post", post))
result["restored"] = len(pending)
""",
}


def load(script_name):
	"""The functions the script defines, loaded the way processa_rules.site_rules does: no map step."""
	namespace = {"frappe": frappe, "doc": frappe._dict(), "task_data": {}, "result": {}, "bpmn_id": ""}
	exec(SCRIPTS[script_name], namespace)
	return namespace


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)

	def test_the_script_never_asks_the_validator_for_ignore_permissions(self):
		self.assertNotIn("ignore_permissions", SCRIPTS["Generate Due Contract Invoices"])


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


# ----------------------------------------------------------------------------------------------
# Contract Inactivation Lifecycle: the scripts the map runs and the two Python entry points.
# ----------------------------------------------------------------------------------------------
CONTRACTS_MODULE = "one_fm.operations.doctype.contracts.contracts"
SENDEMAIL = "one_fm.processor.sendemail"
INACT_PROJECT = "Test Inact Project"
INACT_CLIENT = "TEST-CLIENT-INACT"
INACT_USER = "test_inact_notify@example.com"
INACT_PREFIX = "TINACT"
BUILD_SCHEDULES = "one_fm.operations.doctype.operations_post.operations_post.create_post_schedule_for_operations_post"


def run_script(script_name, contract_name, task_data=None):
	"""Run a script body the way the map does, for one contract, and return its result."""
	namespace = {
		"frappe": frappe,
		"doc": frappe._dict(name=contract_name),
		"task_data": task_data or {},
		"result": {},
		"bpmn_id": "test",
	}
	exec(SCRIPTS[script_name], namespace)
	return namespace["result"]


class TestStartContractProcess(FrappeTestCase):
	"""AC1: start_contract_process."""

	def test_throws_when_no_active_model_exists(self):
		from one_fm.operations.doctype.contracts.contracts import start_contract_process

		with patch("frappe.db.get_value", return_value=None) as lookup, \
				patch("processa.processa_engine.instances.starting.start_process") as start:
			with self.assertRaises(frappe.ValidationError):
				start_contract_process("K", "some_process")
		self.assertEqual(lookup.call_args.args[1], {"process_id": "some_process", "is_active": 1})
		start.assert_not_called()

	def test_throws_when_the_contract_has_an_open_instance(self):
		from one_fm.operations.doctype.contracts.contracts import start_contract_process

		with patch("frappe.db.get_value", return_value="Model"), \
				patch("frappe.db.exists", return_value=True) as exists, \
				patch("processa.processa_engine.instances.starting.start_process") as start:
			with self.assertRaises(frappe.ValidationError):
				start_contract_process("K", "some_process")
		filters = exists.call_args.args[1]
		self.assertEqual(filters["context_docname"], "K")
		self.assertEqual(filters["process_model"], "Model")
		start.assert_not_called()

	def test_starts_the_process_with_the_initial_data(self):
		from one_fm.operations.doctype.contracts.contracts import start_contract_process

		with patch("frappe.db.get_value", return_value="Model"), \
				patch("frappe.db.exists", return_value=None), \
				patch("processa.processa_engine.instances.starting.start_process", return_value="INSTANCE") as start:
			result = start_contract_process("K", "some_process", {"trigger_type": "manual"})
		start.assert_called_once_with("Model", "Contracts", "K", frappe.as_json({"trigger_type": "manual"}))
		self.assertEqual(result, "INSTANCE")


class TestStartContractInactivation(FrappeTestCase):
	"""AC4.6: start_contract_inactivation."""

	def test_refused_without_write_permission(self):
		from one_fm.operations.doctype.contracts.contracts import start_contract_inactivation

		contract = MagicMock()
		contract.check_permission.side_effect = frappe.PermissionError
		with patch("frappe.get_doc", return_value=contract), patch(CONTRACTS_MODULE + ".start_contract_process") as start:
			with self.assertRaises(frappe.PermissionError):
				start_contract_inactivation("K", "2026-12-31")
		contract.check_permission.assert_called_once_with("write")
		start.assert_not_called()

	def test_refused_with_an_open_instance(self):
		from one_fm.operations.doctype.contracts.contracts import start_contract_inactivation

		with patch("frappe.get_doc", return_value=MagicMock()), \
				patch("frappe.db.get_value", return_value="Model"), \
				patch("frappe.db.exists", return_value=True), \
				patch("processa.processa_engine.instances.starting.start_process") as start:
			with self.assertRaises(frappe.ValidationError):
				start_contract_inactivation("K", "2026-12-31")
		start.assert_not_called()

	def test_starts_a_manual_instance_with_the_end_date(self):
		from one_fm.operations.doctype.contracts.contracts import (
			CONTRACT_INACTIVATION_PROCESS_ID,
			start_contract_inactivation,
		)

		contract = MagicMock()
		with patch("frappe.get_doc", return_value=contract), \
				patch(CONTRACTS_MODULE + ".start_contract_process", return_value="INSTANCE") as start:
			result = start_contract_inactivation("K", "2026-12-31")
		contract.check_permission.assert_called_once_with("write")
		start.assert_called_once_with(
			"K",
			CONTRACT_INACTIVATION_PROCESS_ID,
			{"trigger_type": "manual", "inactivation_end_date": "2026-12-31"},
		)
		self.assertEqual(result, "INSTANCE")


class TestRequestInactivation(FrappeTestCase):
	"""AC4.5: the Request Inactivation script, with the database calls replaced."""

	def request(self, open_instances=(), failing=()):
		def start(name, process_id, initial_data=None):
			if name in failing:
				raise frappe.ValidationError("boom")

		def exists(doctype, filters=None):
			return doctype == "BPMN Process Instance" and filters["context_docname"] in open_instances

		with patch("frappe.get_all", return_value=["A", "B", "C", "D"]) as get_all, \
				patch("frappe.db.get_value", return_value="Model"), \
				patch("frappe.db.exists", side_effect=exists), \
				patch(CONTRACTS_MODULE + ".start_contract_process", side_effect=start) as starter, \
				patch("frappe.log_error") as log_error, \
				patch("frappe.db.savepoint"), \
				patch("frappe.db.rollback") as rollback:
			result = run_script("Request Inactivation", "ignored")
		return result, get_all, starter, log_error, rollback

	def test_starts_one_instance_per_active_contract_past_its_end_date(self):
		result, get_all, starter, log_error, rollback = self.request()
		self.assertEqual(
			get_all.call_args.kwargs["filters"],
			{"workflow_state": "Active", "end_date": ["<", frappe.utils.today()]},
		)
		self.assertEqual([c.args[0] for c in starter.call_args_list], ["A", "B", "C", "D"])
		self.assertEqual(starter.call_args_list[0].args[2], {"trigger_type": "scheduled"})
		self.assertEqual(result["started"], ["A", "B", "C", "D"])
		log_error.assert_not_called()

	def test_skips_a_contract_with_an_open_instance(self):
		result, get_all, starter, log_error, rollback = self.request(open_instances=("B",))
		self.assertEqual([c.args[0] for c in starter.call_args_list], ["A", "C", "D"])
		self.assertEqual(result["skipped"], ["B"])
		self.assertEqual(result["started"], ["A", "C", "D"])

	def test_one_failure_is_logged_and_the_rest_still_start(self):
		result, get_all, starter, log_error, rollback = self.request(failing=("A",))
		self.assertEqual([c.args[0] for c in starter.call_args_list], ["A", "B", "C", "D"])
		self.assertEqual(result["failed"], ["A"])
		self.assertEqual(result["started"], ["B", "C", "D"])
		self.assertEqual(log_error.call_count, 1)
		rollback.assert_called_once_with(save_point="request_inactivation")


class TestContractInactivationScripts(FrappeTestCase):
	"""AC4.1 - AC4.4 and AC4.7: the scripts against real records."""

	def setUp(self):
		frappe.set_user("Administrator")
		self.cleanup()

		if not frappe.db.exists("Customer", INACT_CLIENT):
			frappe.get_doc({
				"doctype": "Customer",
				"customer_name": INACT_CLIENT,
				"customer_name_in_arabic": INACT_CLIENT,
				"customer_group": "Commercial",
				"territory": "All Territories",
			}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "Project", "project_name": INACT_PROJECT}).insert(ignore_permissions=True)

		self.start_date = frappe.utils.add_days(frappe.utils.nowdate(), -60)
		self.end_date = frappe.utils.add_days(frappe.utils.nowdate(), 10)
		self.contract = self.make_contract(INACT_PROJECT)

		self.site = self.make_ops("Operations Site", "Site")
		self.shift = self.make_ops("Operations Shift", "Shift")
		self.role = self.make_ops("Operations Role", "Role")
		self.post = self.make_ops("Operations Post", "Post", start_date=self.start_date, end_date=self.end_date)
		self.site_off = self.make_ops("Operations Site", "Site Off", status="Inactive")

		settings = frappe.get_single("Operation Settings")
		settings.append("contract_inactivation_recipients", {"user": INACT_USER})
		settings.flags.ignore_validate = True
		settings.flags.ignore_mandatory = True
		settings.save(ignore_permissions=True)

	def tearDown(self):
		frappe.db.rollback()
		self.cleanup()
		frappe.db.rollback()

	def cleanup(self):
		for doctype in ("Operations Site", "Operations Shift", "Operations Role", "Operations Post"):
			frappe.db.delete(doctype, {"name": ("like", INACT_PREFIX + "%")})
		frappe.db.delete("Employee", {"name": ("like", INACT_PREFIX + "%")})
		frappe.db.delete("Employee Schedule", {"name": ("like", INACT_PREFIX + "%")})
		frappe.db.delete("Post Schedule", {"name": ("like", INACT_PREFIX + "%")})
		frappe.db.delete("Contracts", {"project": ("like", "Test Inact%")})
		frappe.db.delete("Project", {"name": ("like", "Test Inact%")})
		frappe.db.delete("Action User", {"parent": "Operation Settings", "user": INACT_USER})

	def make_contract(self, project):
		contract = frappe.get_doc({
			"doctype": "Contracts",
			"client": INACT_CLIENT,
			"project": project,
			"start_date": self.start_date,
			"end_date": self.end_date,
			"workflow_state": "Draft",
		}).insert(ignore_permissions=True)
		contract.db_set("workflow_state", "Active")
		return contract

	def make_ops(self, doctype, label, status="Active", **extra):
		values = {"doctype": doctype, "name": f"{INACT_PREFIX} {label}", "project": INACT_PROJECT, "status": status}
		values.update(extra)
		frappe.get_doc(values).db_insert()
		return values["name"]

	def make_employee(self, label, **extra):
		name = f"{INACT_PREFIX}-EMP-{label}"
		frappe.get_doc({"doctype": "Employee", "name": name, "employee_name": name, "status": "Active", **extra}).db_insert()
		return name

	def status(self, doctype, name):
		return frappe.db.get_value(doctype, name, "status")

	def records(self):
		return frappe.get_all(
			"Contract Deactivated Record",
			filters={"parent": self.contract.name},
			fields=["reference_doctype", "reference_name", "restored_on"],
		)

	# AC4.1
	def test_check_end_date(self):
		today = frappe.utils.nowdate()
		for end_date, passed in (
			(frappe.utils.add_days(today, -3), True),
			(today, True),
			(frappe.utils.add_days(today, 5), False),
		):
			frappe.db.set_value("Contracts", self.contract.name, "end_date", end_date)
			result = run_script("Check End Date", self.contract.name)
			self.assertEqual(result["end_date_passed"], passed, end_date)
			if passed:
				self.assertNotIn("inactivate_at", result)
			else:
				self.assertEqual(result["inactivate_at"], str(frappe.utils.add_days(end_date, 1)))

	# AC4.2
	@patch(SENDEMAIL)
	def test_another_active_contract_on_the_project_blocks(self, sendemail):
		other = self.make_contract(INACT_PROJECT)
		result = run_script("Check Active Employees", self.contract.name)
		self.assertTrue(result["blocked"])
		self.assertIn(other.name, result["block_reason"])
		sendemail.assert_called_once()
		self.assertEqual(sendemail.call_args.kwargs["recipients"], [INACT_USER])

	@patch(SENDEMAIL)
	def test_an_active_employee_on_a_site_blocks(self, sendemail):
		employee = self.make_employee("SITE", site=self.site)
		result = run_script("Check Active Employees", self.contract.name)
		self.assertTrue(result["blocked"])
		self.assertIn(employee, result["block_reason"])
		sendemail.assert_called_once()

	@patch(SENDEMAIL)
	def test_an_active_employee_on_a_shift_blocks(self, sendemail):
		employee = self.make_employee("SHIFT", shift=self.shift)
		result = run_script("Check Active Employees", self.contract.name)
		self.assertTrue(result["blocked"])
		self.assertIn(employee, result["block_reason"])
		sendemail.assert_called_once()

	@patch(SENDEMAIL)
	def test_a_clear_project_is_not_blocked(self, sendemail):
		result = run_script("Check Active Employees", self.contract.name)
		self.assertFalse(result["blocked"])
		sendemail.assert_not_called()

	# AC4.3
	def test_deactivate_records_each_row_once_and_a_second_run_adds_nothing(self):
		result = run_script("Deactivate Operations", self.contract.name)
		self.assertEqual(result["switched_off"], 4)
		expected = {
			("Project", INACT_PROJECT),
			("Operations Site", self.site),
			("Operations Shift", self.shift),
			("Operations Role", self.role),
			("Operations Post", self.post),
		}
		self.assertEqual({(r.reference_doctype, r.reference_name) for r in self.records()}, expected)
		self.assertEqual(len(self.records()), 5)
		for doctype, name in expected - {("Project", INACT_PROJECT)}:
			self.assertEqual(self.status(doctype, name), "Inactive")
		self.assertEqual(frappe.db.get_value("Project", INACT_PROJECT, "status"), "Completed")

		run_script("Deactivate Operations", self.contract.name)
		self.assertEqual(len(self.records()), 5)

	def test_restore_brings_back_only_the_recorded_rows(self):
		run_script("Deactivate Operations", self.contract.name)
		with patch(BUILD_SCHEDULES) as build:
			result = run_script("Restore Operations", self.contract.name)
			self.assertEqual(result["restored"], 5)
			for doctype, name in (
				("Operations Site", self.site),
				("Operations Shift", self.shift),
				("Operations Role", self.role),
				("Operations Post", self.post),
			):
				self.assertEqual(self.status(doctype, name), "Active")
			# Off before the contract went Inactive, so it was never recorded and stays off.
			self.assertEqual(self.status("Operations Site", self.site_off), "Inactive")
			self.assertEqual(frappe.db.get_value("Project", INACT_PROJECT, "status"), "Open")
			self.assertEqual(str(frappe.db.get_value("Operations Post", self.post, "end_date")), str(self.end_date))
			self.assertTrue(all(r.restored_on for r in self.records()))
			self.assertEqual(build.call_count, 1)
			self.assertEqual(build.call_args.args[0].name, self.post)

			# Nothing is pending any more, so a second run changes nothing.
			self.assertEqual(run_script("Restore Operations", self.contract.name)["restored"], 0)
			self.assertEqual(build.call_count, 1)

	# AC4.4
	def test_cancel_future_post_schedules_keeps_today_and_the_past(self):
		today = frappe.utils.nowdate()
		days = {"past": -3, "today": 0, "tomorrow": 1, "later": 9}
		for label, offset in days.items():
			date = frappe.utils.add_days(today, offset)
			frappe.get_doc({
				"doctype": "Post Schedule", "name": f"{INACT_PREFIX}-PS-{label}", "project": INACT_PROJECT, "date": date,
			}).db_insert()
			frappe.get_doc({
				"doctype": "Employee Schedule", "name": f"{INACT_PREFIX}-ES-{label}", "project": INACT_PROJECT, "date": date,
			}).db_insert()
		# A schedule that belongs to the project only through its Shift.
		frappe.get_doc({
			"doctype": "Employee Schedule", "name": f"{INACT_PREFIX}-ES-shift", "shift": self.shift,
			"date": frappe.utils.add_days(today, 4),
		}).db_insert()

		run_script("Cancel Future Post Schedules", self.contract.name)

		for doctype, prefix in (("Post Schedule", "PS"), ("Employee Schedule", "ES")):
			for label in ("past", "today"):
				self.assertTrue(frappe.db.exists(doctype, f"{INACT_PREFIX}-{prefix}-{label}"), f"{doctype} {label}")
			for label in ("tomorrow", "later"):
				self.assertFalse(frappe.db.exists(doctype, f"{INACT_PREFIX}-{prefix}-{label}"), f"{doctype} {label}")
		self.assertFalse(frappe.db.exists("Employee Schedule", f"{INACT_PREFIX}-ES-shift"))

	# AC4.7
	def test_apply_end_date_then_update_project_dates_moves_the_project_end_date(self):
		new_end = str(frappe.utils.add_days(frappe.utils.nowdate(), 40))
		result = run_script(
			"Apply End Date", self.contract.name, {"trigger_type": "manual", "inactivation_end_date": new_end}
		)
		self.assertEqual(result["end_date"], new_end)
		self.assertEqual(str(frappe.db.get_value("Contracts", self.contract.name, "end_date")), new_end)
		self.assertEqual(frappe.db.get_value("Contracts", self.contract.name, "is_auto_renewal"), 0)
		# Update Project Dates is shared with WI-004936 and is imported once there.
		if "Update Project Dates" in SCRIPTS:
			run_script("Update Project Dates", self.contract.name)
		self.assertEqual(str(frappe.db.get_value("Project", INACT_PROJECT, "expected_end_date")), new_end)

	def test_apply_end_date_leaves_a_scheduled_start_alone(self):
		result = run_script("Apply End Date", self.contract.name, {"trigger_type": "scheduled"})
		self.assertNotIn("end_date", result)
		self.assertEqual(str(frappe.db.get_value("Contracts", self.contract.name, "end_date")), str(self.end_date))

	# Removed Python
	def test_the_python_the_map_covers_is_gone(self):
		from one_fm.operations.doctype.contracts import contracts

		for name in (
			"set_contract_inactive", "auto_deactivate_contracts", "notify_deactivation_blocked",
			"purge_future_schedules", "rebuild_post_schedules", "ContractDeactivationBlocked", "CASCADE_DOCTYPES",
		):
			self.assertFalse(hasattr(contracts, name), name)
		for name in (
			"check_no_active_employees", "deactivate_operations", "add_deactivated_record", "reactivate_operations",
			"get_inactivation_recipients", "send_inactivation_email",
		):
			self.assertFalse(hasattr(contracts.Contracts, name), name)
