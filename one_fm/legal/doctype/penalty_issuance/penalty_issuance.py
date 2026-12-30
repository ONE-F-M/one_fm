# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from frappe.utils import cint, flt, getdate, now_datetime
from frappe import _
from pypika import CustomFunction, Interval
from pypika.functions import Cast

# The Initiate Penalty Issuance process owns the lifecycle: the checks before submit, the
# manual-location notice to Legal and the routing to an HR Enquiry or a Legal Investigation.
class PenaltyIssuance(Document):
	def before_insert(self):
		self.set_issuer()

	def before_validate(self):
		if not self.is_new() and self.has_value_changed("issuing_employee"):
			frappe.throw(_("The issuer of a Penalty Issuance cannot be changed."))

	def set_issuer(self):
		"""The issuer is the session user's employee, the issuing time the server's clock.
		Only Administrator, as which scheduled jobs run, may pass an issuer."""
		issuer = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
		if not issuer:
			if frappe.session.user != "Administrator":
				frappe.throw(_("Your user is not linked to an Employee, so you cannot issue a penalty."))
			issuer = self.issuing_employee
		if issuer:
			self.issuing_employee = issuer
			self.employee_name, self.designation = frappe.db.get_value(
				"Employee", issuer, ["employee_name", "designation"]
			) or (None, None)
		self.issuing_time = now_datetime()
		self.location = self.location or self.penalty_location


def append_details(doc, details: list) -> list:
	"""Append the client's penalty rows without its file URLs; return the (row, photo) pairs to save."""
	photos = []
	for detail in details:
		row = doc.append(
			"penalty_issuance_details",
			{field: detail.get(field) for field in ("penalty_type", "penalty_type_arabic", "exact_notes")},
		)
		if detail.get("attachments") and detail.get("attachment_name"):
			photos.append((row, {"attachment_name": detail["attachment_name"], "attachment": detail["attachments"]}))
	return photos


def insert_and_submit(doc, photos: list):
	"""Insert, save each (row or None, photo) as a private File, then submit."""
	from one_fm.api.v1.utils import handle_attachment_internal

	frappe.db.savepoint("penalty_issuance")
	try:
		doc.insert()
		for row, photo in photos:
			handle_attachment_internal(doc, row, photo, "attachments")
	except Exception:
		frappe.db.rollback(save_point="penalty_issuance")
		raise

	# The URLs were written straight to the rows; submitting a stale copy would blank them.
	doc.reload()
	submit_through_process(doc)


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
def get_current_penalty_location(location: str, penalty_occurence_time: str):
	frappe.has_permission("Penalty Issuance", "create", throw=True)
	latitude, longitude = location.split(",")
	site = get_closest_site(flt(latitude), flt(longitude))

	if not site or site[0].distance > 100:
		frappe.throw(_("No active shift and site found matching current time and location. Please enter manually."))

	#Check for active shift at the closest site.
	active_shift = get_shifts_running_at(site[0].name, penalty_occurence_time)

	if len(active_shift) > 0:
		return {
			'shift': active_shift[0].name,
			'site': site[0].name,
			'site_location': site[0].site_location,
			'project': site[0].project
		}
	else:
		return ''

def get_closest_site(latitude: float, longitude: float):
	"""The Operations Site nearest the point, with its distance in metres."""
	acos, sin, cos = (CustomFunction(name, ["angle"]) for name in ("acos", "sin", "cos"))
	pi = CustomFunction("pi", [])
	Location = frappe.qb.DocType("Location")
	Site = frappe.qb.DocType("Operations Site")
	angle = acos(
		sin(latitude * pi() / 180) * sin(Location.latitude * pi() / 180)
		+ cos(latitude * pi() / 180) * cos(Location.latitude * pi() / 180)
		* cos((longitude - Location.longitude) * pi() / 180)
	)
	distance = angle * 180 / pi() * 60 * 1.1515 * 1.609344 * 1000
	return (
		frappe.qb.from_(Location)
		.inner_join(Site).on(Site.site_location == Location.name)
		.select(distance.as_("distance"), Site.name, Site.site_location, Site.project)
		.orderby(distance)
		.limit(1)
	).run(as_dict=True)


def get_shifts_running_at(site: str, time: str):
	"""Operations Shifts of the site whose hours cover the time, overnight ones included."""
	add_interval = CustomFunction("DATE_ADD", ["date", "interval"])
	when = CustomFunction("IF", ["condition", "then", "otherwise"])
	Shift = frappe.qb.DocType("Operations Shift")
	start = Cast(Shift.start_time, "datetime")
	end = Cast(Shift.end_time, "datetime")
	end = when(Shift.end_time < Shift.start_time, add_interval(end, Interval(days=1)), end)
	return (
		frappe.qb.from_(Shift)
		.select(Shift.name)
		.where(Shift.site == site)
		.where(Cast(time, "datetime").between(start, end))
	).run(as_dict=True)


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
