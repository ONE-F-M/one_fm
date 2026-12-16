# Copyright (c) 2025, ONE FM and contributors
# For license information, please see license.txt
import json
import re

import frappe
from frappe.model.document import Document
from frappe.utils import getdate


class ContractComplianceChecker(Document):
	pass


def _determine_issue_type(comment: str) -> str:
	"""Determine the compliance issue type from the comment text.

	Returns one of: operations_role, operations_post, employee_schedule, post_schedule, or empty string.
	Priority order ensures the most fundamental issue is identified first.
	"""
	comment_lower = comment.lower()
	if "no operations roles created" in comment_lower:
		return "operations_role"
	if "operations posts created" in comment_lower or "operations post created" in comment_lower:
		return "operations_post"
	if "employee schedules" in comment_lower:
		return "employee_schedule"
	if "post schedules" in comment_lower or "post schedule" in comment_lower:
		return "post_schedule"
	return ""


def _extract_post_name(comment: str) -> str:
	"""Extract the specific Operations Post name referenced in a post schedule comment.

	Post schedule comments are generated in two shapes:
	  - "No post schedules created for Post (<name>) from <date> to <date>"
	  - "More/Less post schedules created from <date> to <date>, ... for post <name>"

	Returns the first matched post name, or an empty string when none is found.
	"""
	if not comment:
		return ""

	# Shape 1: post name wrapped in parentheses after "for Post ("
	paren_match = re.search(r"for [Pp]ost \((.+?)\) from", comment)
	if paren_match:
		return paren_match.group(1).strip()

	# Shape 2: post name trails "for post " up to end of line
	trailing_match = re.search(r"for post (.+?)(?:\n|$)", comment)
	if trailing_match:
		return trailing_match.group(1).strip()

	return ""


@frappe.whitelist()
def get_take_action_data(
	project: str,
	item: str,
	comment: str,
	from_date: str,
	to_date: str,
) -> dict:
	"""Return redirect path and filter params for the Take Action button.

	Determines the issue type from the comment, resolves the operations context
	(role, shift, site) from the database, and returns the appropriate URL data.
	"""
	if not comment:
		return {}

	issue_type = _determine_issue_type(comment)
	if not issue_type:
		return {}

	# Operations Role issue: redirect to Operations Role list view
	if issue_type == "operations_role":
		return {
			"path": "/app/operations-role",
			"params": {
				"project": project,
				"sale_item": item,
			},
		}

	# Look up the first active Operations Role deterministically
	role = frappe.db.get_value(
		"Operations Role",
		filters={"project": project, "sale_item": item, "status": "Active"},
		fieldname=["name", "shift", "site"],
		order_by="name asc",
		as_dict=True,
	)

	# Fallback to Operations Role list if no roles found
	if not role:
		return {
			"path": "/app/operations-role",
			"params": {
				"project": project,
				"sale_item": item,
			},
		}

	# Operations Post issue: redirect to Operations Post list view.
	# A single row's comment can reference multiple roles, so filter post_template
	# with an "in" condition populated with all active roles for the sale item.
	# This mirrors the roles embedded in the comment (see get_operation_roles).
	# site_shift is intentionally omitted: roles may span different shifts, and a
	# single-shift filter would hide posts belonging to the other roles.
	if issue_type == "operations_post":
		role_names = frappe.get_list(
			"Operations Role",
			filters={"project": project, "sale_item": item, "status": "Active"},
			pluck="name",
			order_by="name asc",
		)
		return {
			"path": "/app/operations-post",
			"params": {
				"project": project,
				# Frappe list view parses ["in", [...]] into an "in" filter
				"post_template": json.dumps(["in", role_names]),
			},
		}

	# Derive year and month from from_date for the Roster calendar
	try:
		date_obj = getdate(from_date)
		year = str(date_obj.year)
		month = str(date_obj.month)
	except Exception:
		from frappe.utils import today
		date_obj = getdate(today())
		year = str(date_obj.year)
		month = str(date_obj.month)

	# Employee Schedule issue: redirect to Roster Staff View
	if issue_type == "employee_schedule":
		return {
			"path": "/app/roster",
			"params": {
				"main_view": "roster",
				"sub_view": "roster",
				"project": project,
				"site": role.site,
				"shift": role.shift,
				"operations_role": role.name,
				"year": year,
				"month": month,
			},
		}

	# Post Schedule issue: redirect to Roster Post View.
	# The comment names the exact Operations Post that is non-compliant, so
	# resolve the site/shift/role from that specific post rather than the first
	# active role — otherwise the redirect filters the wrong shift.
	if issue_type == "post_schedule":
		site = role.site
		shift = role.shift
		operations_role = role.name

		post_name = _extract_post_name(comment)
		if post_name:
			post = frappe.db.get_value(
				"Operations Post",
				post_name,
				["site", "site_shift", "post_template"],
				as_dict=True,
			)
			if post:
				site = post.site
				shift = post.site_shift
				operations_role = post.post_template

		return {
			"path": "/app/roster",
			"params": {
				"main_view": "roster",
				"sub_view": "post",
				"project": project,
				"site": site,
				"shift": shift,
				"operations_role": operations_role,
				"year": year,
				"month": month,
			},
		}

	return {}
