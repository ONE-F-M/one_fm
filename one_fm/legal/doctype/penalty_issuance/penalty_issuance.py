# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from frappe.utils import cint, getdate, now_datetime
from frappe import _

# The Initiate Penalty Issuance process owns the lifecycle: the checks before submit, the
# manual-location notice to Legal and the routing to an HR Enquiry or a Legal Investigation.
class PenaltyIssuance(Document):
	def before_insert(self):
		self.set_issuer()

	def set_issuer(self):
		"""The issuer is the session user's employee, the issuing time the server's clock.
		A caller without an employee (a scheduled job) keeps the issuer it set."""
		issuer = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name") or self.issuing_employee
		if issuer:
			self.issuing_employee = issuer
			self.employee_name, self.designation = frappe.db.get_value(
				"Employee", issuer, ["employee_name", "designation"]
			) or (None, None)
		self.issuing_time = now_datetime()
		self.location = self.location or self.penalty_location


def submit_through_process(doc):
	"""Submit a new issuance by completing its Review Penalty Issuance task, so the process
	submits it and routes it. Falls back to a plain submit where the process is not deployed."""
	from one_fm.grd.processa import complete_action

	if not complete_action(doc, "Submit", "Review Penalty Issuance"):
		doc.submit()
		return

	# A failed check reopens Review at Draft; any other state is the process holding the issuance for a later step.
	docstatus, workflow_state = frappe.db.get_value(doc.doctype, doc.name, ["docstatus", "workflow_state"])
	sent_back = (workflow_state or "Draft") == "Draft"
	if docstatus != 1 and sent_back:
		frappe.throw(_("Penalty Issuance {0} was not submitted. Fix the errors shown and submit it again.").format(doc.name))


@frappe.whitelist()
def get_current_penalty_location(location, penalty_occurence_time):
	latitude, longitude = location.split(",")
	site = frappe.db.sql("""
		SELECT
			(((acos(
				sin(( {latitude} * pi() / 180))
				*
				sin(( loc.latitude * pi() / 180)) + cos(( {latitude} * pi() /180 ))
				*
				cos(( loc.latitude  * pi() / 180)) * cos((( {longitude} - loc.longitude) * pi()/180))
			))
			* 180/pi()) * 60 * 1.1515 * 1.609344 * 1000
			)AS distance, os.name, os.site_location, os.project FROM `tabLocation` AS loc, `tabOperations Site` AS os
	WHERE os.site_location = loc.name ORDER BY distance ASC """.format(latitude=latitude, longitude=longitude), as_dict=1)

	site_name = site[0].name

	if not site or (site and site[0].distance > 100):
		frappe.throw(_("No active shift and site found matching current time and location. Please enter manually."))

	#Check for active shift at the closest site.
	active_shift = frappe.db.sql("""
		SELECT 
			name 
		FROM `tabOperations Shift`
		WHERE 
			site="{site_name}" AND
			CAST("{current_time}" as datetime) 
			BETWEEN
				CAST(start_time as datetime) 
			AND 
				IF(end_time < start_time, DATE_ADD(CAST(end_time as datetime), INTERVAL 1 DAY), CAST(end_time as datetime)) 
			
	""".format(current_time=penalty_occurence_time, site_name=site_name), as_dict=1)

	if len(active_shift) > 0:
		return {
			'shift': active_shift[0].name,
			'site': site[0].name,
			'site_location': site[0].site_location,
			'project': site[0].project
		}
	else:
		return ''

# Roles that see every Penalty Issuance. Legal User is the read-only viewer role, so it must
# outrank Penalty Issuer: a supervisor holding both would otherwise see only his own penalties.
PENALTY_VIEW_ALL_ROLES = ("Legal Manager", "Legal User")


def get_permission_query_conditions(user=None):
	user = user or frappe.session.user
	user_roles = frappe.get_roles(user)
	if user == "Administrator" or any(role in user_roles for role in PENALTY_VIEW_ALL_ROLES):
		return ""
	if "Penalty Issuer" in user_roles:
		employee = frappe.db.get_value("Employee", {"user_id": user}, "name")
		return "`tabPenalty Issuance`.`issuing_employee` = {employee}".format(
			employee=frappe.db.escape(employee or "")
		)


def has_permission(doc=None, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	user_roles = frappe.get_roles(user)
	if user == "Administrator" or "Penalty Issuer" in user_roles or any(
		role in user_roles for role in PENALTY_VIEW_ALL_ROLES
	):
		return True
	if "Penalty Recipient" in user_roles:
		return False

@frappe.whitelist()
def filter_employees(doctype, txt, searchfield, start, page_len, filters):
	return get_filtered_employees(filters.get("shift"), filters.get("penalty_occurence_time"), txt=txt)


@frappe.whitelist()
def get_filtered_employees(shift, penalty_occurence_time, as_dict=None, txt=None):
	frappe.has_permission("Penalty Issuance", "create", throw=True)
	# Filter Shift Assignment on its own: joining Employee first makes MariaDB probe
	# every employee's assignments, which takes minutes on a large table.
	or_filters = {"employee": ["like", f"%{txt}%"], "employee_name": ["like", f"%{txt}%"]} if txt else None
	rows = frappe.get_all(
		"Shift Assignment",
		filters={"shift": shift, "start_date": getdate(penalty_occurence_time)},
		or_filters=or_filters,
		fields=["employee", "employee_name"],
		order_by="employee asc",
	)
	designations = dict(
		frappe.get_all(
			"Employee", filters={"name": ["in", [row.employee for row in rows]]}, fields=["name", "designation"], as_list=True
		)
	) if rows else {}
	if cint(as_dict):
		return [{**row, "designation": designations.get(row.employee)} for row in rows]
	return [(row.employee, row.employee_name, designations.get(row.employee)) for row in rows]


def list_penalty_types() -> list:
	PenaltyType = frappe.qb.DocType("Penalty Type")
	return (
		frappe.qb.from_(PenaltyType).select(PenaltyType.name, PenaltyType.penalty_name_arabic)
	).run(as_dict=True)


def list_shifts_with_location(active_only: bool = False) -> list:
	Shift = frappe.qb.DocType("Operations Shift")
	Site = frappe.qb.DocType("Operations Site")
	query = (
		frappe.qb.from_(Shift)
		.inner_join(Site).on(Shift.site == Site.name)
		.select(Shift.name, Shift.site, Shift.project, Site.site_location)
		.orderby(Shift.name)
	)
	if active_only:
		query = query.where(Shift.status == "Active")
	return query.run(as_dict=True)
