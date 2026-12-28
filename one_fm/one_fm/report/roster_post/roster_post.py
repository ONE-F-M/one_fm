# Copyright (c) 2013, ONE FM and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import cstr, cint, getdate, add_to_date
from calendar import monthrange
from frappe import msgprint
from frappe.desk.query_report import get_report_doc
from pypika.functions import Extract
import pandas as pd

operations_roles_not_filled = set()

def execute(filters=None):
	if filters:
		days_in_month = monthrange(cint(filters.year), cint(filters.month))[1]
		filters["start_date"] = filters.year + "-" + filters.month + "-" + "1"
		filters["end_date"] = add_to_date(filters["start_date"], days = days_in_month-1)
	# columns = get_columns(filters) 
	# data, chart_data = get_data(filters)
	return RosterPost(filters).run()


class RosterPost(object):
	def __init__(self, filters=None):
		self.filters = frappe._dict(filters or {})

	def run(self):
		self.get_columns()
		self.get_data()

		return self.columns, self.data, None, self.chart

	def get_columns(self):
		self.columns = [{
            "label": _("Date"),
            "fieldname": "date",
            "fieldtype": "Date",
            "width": 150
        }]

		self.columns.append({
			"label": _("Active Posts"),
            "fieldname": "active_posts",
            "fieldtype": "Int",
            "width": 150
		})
		self.columns.append({
			"label": _("Posts Off"),
            "fieldname": "posts_off",
            "fieldtype": "Int",
            "width": 250
		})
		self.columns.append({
			"label": _("Posts filled"),
            "fieldname": "posts_filled",
            "fieldtype": "Int",
            "width": 250
		})
		self.columns.append({
			"label": _("Posts Not filled"),
            "fieldname": "posts_not_filled",
            "fieldtype": "Int",
            "width": 250
		})
		self.columns.append({
			"label": _("Result"),
            "fieldname": "result",
            "fieldtype": "Data",
            "width": 150
		})

	def get_data(self):
		self.data = []
		labels = []
		datasets = [
			{"name": "Active Posts\n\n\n", "values": []},
			{"name": "Posts Off\n\n\n", "values": []},
			{"name": "Posts Filled\n\n\n", "values": []},
			{"name": "Posts Not Filled\n\n\n", "values": []},
		]
		self.chart = {}

		if self.filters:
			for date in pd.date_range(start=self.filters["start_date"], end=self.filters["end_date"]):
				active_posts = len(frappe.db.get_list("Post Schedule", {'post_status': 'Planned', 'date': date}, ["operations_role"]))
				posts_off = len(frappe.db.get_list("Post Schedule", {'post_status': 'Post Off', 'date': date}))

				posts_filled_count = 0
				posts_not_filled_count = 0

				operations_roles = frappe.db.get_list("Post Schedule", ["distinct operations_role", "post_abbrv"])
				for operations_role in operations_roles:
					# For each post type, get all post schedules and employee schedules assigned to the post type
					posts_count = len(frappe.db.get_list("Post Schedule", {'operations_role': operations_role.operations_role, 'date': date, 'post_status': 'Planned'}))
					posts_fill_count = len(frappe.db.get_list("Employee Schedule", {'operations_role': operations_role.operations_role, 'date': date, 'employee_availability': 'Working'}))

					# Compare count of post schedule vs employee schedule for the given post type, compute post filled/not filled count
					if posts_count == posts_fill_count:
						posts_filled_count = posts_filled_count + posts_fill_count
					elif posts_count > posts_fill_count:
						posts_filled_count = posts_filled_count + posts_fill_count
						posts_not_filled_count = posts_not_filled_count + (posts_count - posts_fill_count)
						global operations_roles_not_filled
						operations_roles_not_filled.add(operations_role.operations_role)

				result = "OK"
				if posts_not_filled_count > 0:
					result = "NOT OK"

				row = [
					cstr(date).split(" ")[0],
					active_posts,
					posts_off,
					posts_filled_count,
					posts_not_filled_count,
					result
				]

				self.data.append(row)

				labels.append("...")
				datasets[0]["values"].append(active_posts)
				datasets[1]["values"].append(posts_off)
				datasets[2]["values"].append(posts_filled_count)
				datasets[3]["values"].append(posts_not_filled_count)

			self.chart = {
				"data": {
					"labels": labels,
					"datasets": datasets
				}
			}

			self.chart["type"] = "line"


	def get_active_posts(self, date):
		return frappe.db.get_list("Post Schedule", {'post_status': 'Planned', 'date': date}, ["operations_role"])

	def get_posts_off(self, date):
		return frappe.db.get_list("Post Schedule", {'post_status': 'Post Off', 'date': date})

@frappe.whitelist()
def get_years():
	get_report_doc("Roster Post")
	Record = frappe.qb.DocType("Employee Schedule")
	year = Extract("year", Record.date)
	year_list = frappe.qb.from_(Record).select(year).distinct().orderby(year, order=frappe.qb.desc).run(pluck=True)
	if not year_list:
		year_list = [getdate().year]
	return "\n".join(str(year) for year in year_list)


@frappe.whitelist()
def get_operations_roles_not_filled():
	get_report_doc("Roster Post")
	return operations_roles_not_filled