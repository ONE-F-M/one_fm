"""WI-002301: the endpoint the mobile Uniform Request form submits to.

An employee reports a damaged uniform item: what it is, what size, and a photo of the
damage. Everything else about the resulting Request for Material - who it is for, what
department they are in, how many of the item, who approves it - the employee should not
have to type, so none of it is asked for.
"""

import base64
import datetime
import hashlib

import frappe
from frappe import _

from one_fm.api.v1.utils import response

# The request type a uniform replacement is raised as, and the action that sends it straight
# to the approver: an employee is not filing a draft for themselves to approve later.
INDIVIDUAL = "Individual"
SUBMIT_FOR_APPROVAL = "Submit for Approval"

# One of each. The employee is replacing a damaged item, not ordering stock, so the form
# never asks and the row carries the only quantity that makes sense.
UNIFORM_QTY = 1

# Where the uniform catalogue lives. "Uniform" is a group node that holds no items of its
# own - every uniform sits in one of its children (Jacket, Trouser, Shoes...) - so the
# children are what has to be read. Naming the parent rather than a fixed list of children
# means a new uniform group is offered the day it is created.
UNIFORM_PARENT_GROUP = "Uniform"

# Uniform designs that sit outside that tree. Listed by name because nothing in the data
# marks them as uniform; anything else added under Uniform is picked up on its own.
EXTRA_UNIFORM_ITEM_GROUPS = ("Male & Female Semi Tactical Security Uniform Design",)


@frappe.whitelist()
def create_uniform_request(items=None, schedule_date: str = None) -> dict:
	"""Raise a uniform replacement request for the session user.

	Args:
	    items: list of {item_code, size, attach_photo, requested_description?}.
	           Accepts a JSON string, which is what the app posts.
	    schedule_date: when the employee needs it. Optional - the request can be started
	           without it, and it is asked for before the request goes for approval.

	Returns:
	    dict: message, status_code, data (the created request), error.
	"""
	items = frappe.parse_json(items) if isinstance(items, str) else items

	if not items:
		return response("Bad Request", 400, None, "At least one uniform item is required.")

	employee = frappe.db.get_value(
		"Employee",
		{"user_id": frappe.session.user, "status": "Active"},
		["name", "employee_name", "department"],
		as_dict=True,
	)
	if not employee:
		return response(
			"Bad Request", 400, None,
			"No active employee record is linked to your user, so the request has nobody "
			"to be raised for.",
		)

	missing = _missing_details(items)
	if missing:
		return response("Bad Request", 400, None, missing)

	try:
		request = _build_request(employee, items, schedule_date)
	except frappe.ValidationError as error:
		return response("Bad Request", 400, None, str(error))
	except Exception:
		frappe.log_error(
			title="Could not create a uniform Request for Material",
			message=frappe.get_traceback(),
		)
		return response("Internal Server Error", 500, None, "Could not create the request.")

	return response("Success", 201, request.as_dict(), None)


def _missing_details(items) -> str:
	"""Say which row is short of what, rather than refusing the whole form blankly."""
	for index, item in enumerate(items, start=1):
		if not item.get("item_code"):
			return f"Row {index}: choose the uniform item."
		if not item.get("size"):
			return f"Row {index}: the size of the uniform item is required."
		if not _photo_of(item):
			return f"Row {index}: a photo of the damaged uniform is required."
	return ""


def _photo_of(item):
	"""The photo on a row, however the caller sent it.

	The app captures the damage and posts it as {attachment_name, attachment} with the
	bytes base64-encoded - the same shape the leave application takes - so there is no
	file on the server until this request is saved. A caller that already has a file may
	pass its url as a plain string instead.
	"""
	photo = item.get("attach_photo")
	if isinstance(photo, str):
		return photo.strip()
	if isinstance(photo, dict):
		return photo.get("attachment") and photo.get("attachment_name")
	return None


def _build_request(employee, items, schedule_date):
	"""The Request for Material a uniform submission becomes.

	The approver is not set here: Request for Material already resolves it from the
	employee's Reports To, falling back to the Site Supervisor of their allocated site,
	and duplicating that rule would leave two versions of it to disagree.
	"""
	request = frappe.new_doc("Request for Material")
	request.type = INDIVIDUAL
	request.employee = employee.name
	request.employee_name = employee.employee_name
	request.department = employee.department
	request.requested_by = frappe.session.user
	request.transaction_date = frappe.utils.today()
	if schedule_date:
		request.schedule_date = schedule_date

	# The photos are stored before the insert: validate needs one on every row, and the
	# Request for Material Lifecycle process saves the request as soon as it is inserted.
	photos = [_store_photo(item.get("attach_photo")) for item in items]
	for item, photo in zip(items, photos):
		request.append("items", {
			"item_code": item.get("item_code"),
			"requested_item_name": item.get("item_name"),
			"requested_description": item.get("requested_description"),
			"size": item.get("size"),
			"attach_photo": photo.file_url if photo else item.get("attach_photo"),
			"is_uniform_request": 1,
			"qty": UNIFORM_QTY,
			# The unit is still required on the line, and a uniform is only ever asked
			# for in the unit it is stocked in - so it is read off the item rather than
			# put to an employee who is reporting a torn jacket.
			"uom": frappe.db.get_value("Item", item.get("item_code"), "stock_uom"),
			"conversion_factor": 1,
			# Mirrors what the form does with the header date: the line carries the same
			# one, and stays empty with it until the supervisor sets it.
			"schedule_date": schedule_date,
			# Without this the row is invisible to has_pending_uniform_items and
			# create_employee_uniform, and the approved replacement is never issued.
			"employee": employee.name,
		})

	request.insert(ignore_permissions=True)

	# Attached once the request exists, so the approver can open the private photos.
	for photo in filter(None, photos):
		frappe.db.set_value("File", photo.name, {
			"attached_to_doctype": request.doctype,
			"attached_to_name": request.name,
			"attached_to_field": "attach_photo",
		})

	_submit_for_approval(request)
	request.reload()
	return request


def _store_photo(photo):
	"""A photo sent as bytes, saved as a private File. A url the caller already had is used as is."""
	if not isinstance(photo, dict):
		return None

	name = photo.get("attachment_name") or "uniform.jpg"
	extension = "." + name.split(".")[-1] if "." in name else ".jpg"
	stored_as = hashlib.md5(
		(name + str(datetime.datetime.now())).encode("utf-8")
	).hexdigest() + extension

	return frappe.get_doc({
		"doctype": "File",
		"file_name": stored_as,
		"is_private": 1,
		"content": _decode(photo["attachment"]),
	}).insert()


def _submit_for_approval(request):
	"""Complete the employee's "Submit for Approval" task, which the process opened on insert.

	The process then moves the request to Pending Approval and assigns the approver.
	"""
	from processa.api.instances import complete_task, get_active_bpmn_tasks

	task = next(
		(
			t for t in get_active_bpmn_tasks(request.doctype, request.name)
			if t["can_action"] and any(d.get("action") == SUBMIT_FOR_APPROVAL for d in t["task_actions_detail"])
		),
		None,
	)
	if not task:
		frappe.throw(
			_("Request for Material {0} was saved as a draft but could not be sent for approval.").format(request.name)
		)

	complete_task(task["instance_name"], task["task_id"], frappe.as_json({"action": SUBMIT_FOR_APPROVAL}))


def _decode(attachment: str) -> bytes:
	"""The image bytes, whether or not the caller left the data-URL prefix on.

	FileReader.readAsDataURL yields "data:image/jpeg;base64,...", and whether the prefix
	is stripped before sending depends on which helper the screen happens to use - the
	app has one of each. Decoding either shape here means the two repositories can ship
	without having to agree first.
	"""
	if "," in attachment[:64] and attachment.lstrip().startswith("data:"):
		attachment = attachment.split(",", 1)[1]
	return base64.b64decode(attachment)


@frappe.whitelist()
def get_uniform_items() -> dict:
	"""The uniform items this employee can ask to have replaced.

	Their own issued uniform first - a replacement is usually for something they were
	given - then the rest of the catalogue behind it. Their own list alone is not enough:
	it is only ever a handful of rows, and an employee whose issue predates the register,
	or who was handed something off the shelf, would have no way to name what tore.
	"""
	employee = frappe.db.get_value(
		"Employee", {"user_id": frappe.session.user, "status": "Active"}, "name"
	)
	if not employee:
		return response(
			"Bad Request", 400, None,
			"No active employee record is linked to your user.",
		)

	items = _issued_uniform_items(employee)
	issued = {item["item_code"] for item in items}
	items += [item for item in _uniform_catalogue() if item["item_code"] not in issued]

	return response("Success", 200, items, None)


def _issued_uniform_items(employee) -> list:
	"""What this employee was actually issued, most recent first, one row per item."""
	Item = frappe.qb.DocType("Employee Uniform Item")
	Uniform = frappe.qb.DocType("Employee Uniform")
	rows = (
		frappe.qb.from_(Item)
		.inner_join(Uniform).on(Uniform.name == Item.parent)
		.select(Item.item.as_("item_code"), Item.item_name)
		.where(Uniform.employee == employee)
		.where(Uniform.type == "Issue")
		.where(Uniform.docstatus == 1)
		.where(Item.item.isnotnull())
		.orderby(Uniform.issued_on, order=frappe.qb.desc)
	).run(as_dict=True)

	seen, items = set(), []
	for row in rows:
		if row.item_code in seen:
			continue
		seen.add(row.item_code)
		items.append({"item_code": row.item_code, "item_name": row.item_name or row.item_code})
	return items


def _uniform_item_groups() -> list:
	"""Every group a uniform item can sit in."""
	children = frappe.get_all(
		"Item Group", filters={"parent_item_group": UNIFORM_PARENT_GROUP}, pluck="name"
	)
	return [UNIFORM_PARENT_GROUP, *children, *EXTRA_UNIFORM_ITEM_GROUPS]


def _uniform_catalogue() -> list:
	return [
		{"item_code": row.name, "item_name": row.item_name or row.name}
		for row in frappe.get_all(
			"Item",
			filters={"item_group": ["in", _uniform_item_groups()], "disabled": 0},
			fields=["name", "item_name"],
			order_by="item_name asc",
		)
	]
