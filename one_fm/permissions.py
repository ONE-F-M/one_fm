import json
from urllib.parse import quote
import frappe
import frappe.defaults
import frappe.desk.form.meta
import frappe.share
import frappe.utils
from frappe import _, _dict
from frappe.desk.form.document_follow import is_document_followed
from frappe.model.utils import is_virtual_doctype
from frappe.model.utils.user_settings import get_user_settings
from frappe.permissions import get_doc_permissions
from frappe.utils.data import cstr
from one_fm.overrides.shift_request import get_manager
from one_fm.utils import (
    check_employee_permission_on_doc, get_approver_for_many_employees, has_super_user_role
)




def extend_user_permission(user: str) -> list:
    """
    Extend the user permissions to include all active employees
    that report to the user's employee ID, or are part of the shifts,
    sites, or projects managed by the user.

    Args:
        user (str): The system user.

    Returns:
        list: A list of unique employee names.
    """
    employee_ids = set()
    employee_id = get_employee_doc(user)

    # Direct reports
    direct_reports = frappe.get_all("Employee", filters={
        'reports_to': employee_id
    }, fields=["name"])
    employee_ids.update(emp["name"] for emp in direct_reports)

    # Related fields to check
    related_fields = {
        'Operations Shift': 'shift',
        'Operations Site': 'site',
        'Project': 'project'
    }

    for doctype, field in related_fields.items():
        values = get_manager(doctype, employee_id) or []
        if values:
            related_employees = frappe.get_all("Employee", filters={
                field: ['in', values]
            }, fields=["name"])
            employee_ids.update(emp["name"] for emp in related_employees)

    return list(employee_ids)
	

def get_employee_doc(user):
    emp= frappe.get_value("Employee",{'user_id':user})
    return emp if emp else None



@frappe.whitelist()
def get_custom_user_permissions(user=None):
	"""Get all users permissions for the user as a dict of doctype"""
	# if this is called from client-side,
	# user can access only his/her user permissions
	if frappe.request and frappe.local.form_dict.cmd == "get_user_permissions":
		user = frappe.session.user

	if not user:
		user = frappe.session.user

	if not user or user in ("Administrator", "Guest"):
		return {}

	cached_user_permissions = frappe.cache().hget("user_permissions", user)
	 	 
	if cached_user_permissions is not None:
		return cached_user_permissions

	out = {}

	def add_doc_to_perm(perm, doc_name, is_default):
		# group rules for each type
		# for example if allow is "Customer", then build all allowed customers
		# in a list
		if not out.get(perm.allow):
			out[perm.allow] = []

		out[perm.allow].append(
			frappe._dict(
				{"doc": doc_name, "applicable_for": perm.get("applicable_for"), "is_default": is_default}
			)
		)

	try:
		for perm in frappe.get_all(
			"User Permission",
			fields=["allow", "for_value", "applicable_for", "is_default", "hide_descendants"],
			filters=dict(user=user),
		):

			meta = frappe.get_meta(perm.allow)
			add_doc_to_perm(perm, perm.for_value, perm.is_default)

			if meta.is_nested_set() and not perm.hide_descendants:
				decendants = frappe.db.get_descendants(perm.allow, perm.for_value)
				for doc in decendants:
					add_doc_to_perm(perm, doc, False)


		out = frappe._dict(out)
		if frappe.get_single("ONEFM General Setting").extend_user_permissions:
			data = extend_user_permission(user)
			if out.get("Employee"):
				if data:
					for each in data:
						out['Employee'].append({'doc':each,'applicable_for':None,'is_default':0})
		frappe.cache().hset("user_permissions", user, out)
		
	except frappe.db.SQLError as e:
		if frappe.db.is_table_missing(e):
			# called from patch
			pass
	
    
	return out


@frappe.whitelist()
def getdoc(doctype, name, user=None):
    """
    Loads a doclist for a given document. This method is called directly from the client.
    Requries "doctype", "name" as form variables.
    Will also call the "onload" method on the document.
    """
    if not (doctype and name):
        raise Exception("doctype and name required!")

    if not name:
        name = doctype

    if not is_virtual_doctype(doctype) and not frappe.db.exists(doctype, name):
        return []

    doc = frappe.get_doc(doctype, name)

    # check if reports to# raise frappe.PermissionError(("read", doctype, name))
    check_employee_permission_on_doc(doc)
    run_onload(doc)


    if not doc.has_permission("read"):
        frappe.flags.error_message = _("Insufficient Permission for {0}").format(
            frappe.bold(doctype + " " + name)
		)
        raise frappe.PermissionError(("read", doctype, name))

    doc.apply_fieldlevel_read_permissions()

	# # add file list
    doc.add_viewed()
    get_docinfo(doc)

    doc.add_seen()
    set_link_titles(doc)
    if frappe.response.docs is None:
        frappe.local.response = _dict({"docs": []})
    frappe.response.docs.append(doc)


@frappe.whitelist()
def getdoctype(doctype, with_parent=False, cached_timestamp=None):
	"""load doctype"""

	docs = []
	parent_dt = None

	# with parent (called from report builder)
	if with_parent and (parent_dt := frappe.model.meta.get_parent_dt(doctype)):
		docs = get_meta_bundle(parent_dt)
		frappe.response["parent_dt"] = parent_dt

	if not docs:
		docs = get_meta_bundle(doctype)

	frappe.response["user_settings"] = get_user_settings(parent_dt or doctype)

	if cached_timestamp and docs[0].modified == cached_timestamp:
		return "use_cache"

	frappe.response.docs.extend(docs)


def get_meta_bundle(doctype):
	bundle = [frappe.desk.form.meta.get_meta(doctype)]
	for df in bundle[0].fields:
		if df.fieldtype in frappe.model.table_fields:
			bundle.append(frappe.desk.form.meta.get_meta(df.options, not frappe.conf.developer_mode))
	return bundle


@frappe.whitelist()
def get_docinfo(doc=None, doctype=None, name=None):
	if not doc:
		doc = frappe.get_doc(doctype, name)
		if not doc.has_permission("read"):
			raise frappe.PermissionError

	all_communications = _get_communications(doc.doctype, doc.name)
	automated_messages = [
		msg for msg in all_communications if msg["communication_type"] == "Automated Message"
	]
	communications_except_auto_messages = [
		msg for msg in all_communications if msg["communication_type"] != "Automated Message"
	]

	docinfo = frappe._dict(user_info={})

	add_comments(doc, docinfo)

	docinfo.update(
		{
			"doctype": doc.doctype,
			"name": doc.name,
			"attachments": get_attachments(doc.doctype, doc.name),
			"communications": communications_except_auto_messages,
			"automated_messages": automated_messages,
			"total_comments": len(json.loads(doc.get("_comments") or "[]")),
			"versions": get_versions(doc),
			"assignments": get_assignments(doc.doctype, str(doc.name)),
			"permissions": get_doc_permissions(doc),
			"shared": frappe.share.get_users(doc.doctype, str(doc.name)),
			"views": get_view_logs(doc.doctype, doc.name),
			"energy_point_logs": get_point_logs(doc.doctype, doc.name),
			"additional_timeline_content": get_additional_timeline_content(doc.doctype, doc.name),
			"milestones": get_milestones(doc.doctype, doc.name),
			"is_document_followed": is_document_followed(doc.doctype, doc.name, frappe.session.user),
			"tags": get_tags(doc.doctype, doc.name),
			"document_email": get_document_email(doc.doctype, doc.name),
		}
	)

	update_user_info(docinfo)

	frappe.response["docinfo"] = docinfo


def add_comments(doc, docinfo):
	# divide comments into separate lists
	docinfo.comments = []
	docinfo.shared = []
	docinfo.assignment_logs = []
	docinfo.attachment_logs = []
	docinfo.info_logs = []
	docinfo.like_logs = []
	docinfo.workflow_logs = []

	comments = frappe.get_all(
		"Comment",
		fields=["name", "creation", "content", "owner", "comment_type"],
		filters={"reference_doctype": doc.doctype, "reference_name": doc.name},
	)

	for c in comments:
		if c.comment_type == "Comment":
			c.content = frappe.utils.markdown(c.content)
			docinfo.comments.append(c)

		elif c.comment_type in ("Shared", "Unshared"):
			docinfo.shared.append(c)

		elif c.comment_type in ("Assignment Completed", "Assigned"):
			docinfo.assignment_logs.append(c)

		elif c.comment_type in ("Attachment", "Attachment Removed"):
			docinfo.attachment_logs.append(c)

		elif c.comment_type in ("Info", "Edit", "Label"):
			docinfo.info_logs.append(c)

		elif c.comment_type == "Like":
			docinfo.like_logs.append(c)

		elif c.comment_type == "Workflow":
			docinfo.workflow_logs.append(c)

		frappe.utils.add_user_info(c.owner, docinfo.user_info)

	return comments


def get_milestones(doctype, name):
	return frappe.get_all(
		"Milestone",
		fields=["creation", "owner", "track_field", "value"],
		filters=dict(reference_type=doctype, reference_name=name),
	)


def get_attachments(dt, dn):
	return frappe.get_all(
		"File",
		fields=["name", "file_name", "file_url", "is_private"],
		filters={"attached_to_name": dn, "attached_to_doctype": dt},
	)


def get_versions(doc):
	return frappe.get_all(
		"Version",
		filters=dict(ref_doctype=doc.doctype, docname=doc.name),
		fields=["name", "owner", "creation", "data"],
		limit=10,
		order_by="creation desc",
	)


@frappe.whitelist()
def get_communications(doctype, name, start=0, limit=20):
	doc = frappe.get_doc(doctype, name)
	if not doc.has_permission("read"):
		raise frappe.PermissionError

	return _get_communications(doctype, name, start, limit)


def get_comments(
	doctype: str, name: str, comment_type: str | list[str] = "Comment"
) -> list[frappe._dict]:
	if isinstance(comment_type, list):
		comment_types = comment_type

	elif comment_type == "share":
		comment_types = ["Shared", "Unshared"]

	elif comment_type == "assignment":
		comment_types = ["Assignment Completed", "Assigned"]

	elif comment_type == "attachment":
		comment_types = ["Attachment", "Attachment Removed"]

	else:
		comment_types = [comment_type]

	comments = frappe.get_all(
		"Comment",
		fields=["name", "creation", "content", "owner", "comment_type"],
		filters={
			"reference_doctype": doctype,
			"reference_name": name,
			"comment_type": ["in", comment_types],
		},
	)

	# convert to markdown (legacy ?)
	for c in comments:
		if c.comment_type == "Comment":
			c.content = frappe.utils.markdown(c.content)

	return comments


def get_point_logs(doctype, docname):
	return frappe.get_all(
		"Energy Point Log",
		filters={"reference_doctype": doctype, "reference_name": docname, "type": ["!=", "Review"]},
		fields=["*"],
	)


def _get_communications(doctype, name, start=0, limit=20):
	communications = get_communication_data(doctype, name, start, limit)
	for c in communications:
		if c.communication_type == "Communication":
			c.attachments = json.dumps(
				frappe.get_all(
					"File",
					fields=["file_url", "is_private"],
					filters={"attached_to_doctype": "Communication", "attached_to_name": c.name},
				)
			)

	return communications


def get_communication_data(
	doctype, name, start=0, limit=20, after=None, fields=None, group_by=None, as_dict=True
):
	"""Returns list of communications for a given document"""
	if not fields:
		fields = """
			C.name, C.communication_type, C.communication_medium,
			C.comment_type, C.communication_date, C.content,
			C.sender, C.sender_full_name, C.cc, C.bcc,
			C.creation AS creation, C.subject, C.delivery_status,
			C._liked_by, C.reference_doctype, C.reference_name,
			C.read_by_recipient, C.rating, C.recipients
		"""

	conditions = ""
	if after:
		# find after a particular date
		conditions += """
			AND C.creation > {}
		""".format(
			after
		)

	if doctype == "User":
		conditions += """
			AND NOT (C.reference_doctype='User' AND C.communication_type='Communication')
		"""

	# communications linked to reference_doctype
	part1 = """
		SELECT {fields}
		FROM `tabCommunication` as C
		WHERE C.communication_type IN ('Communication', 'Feedback', 'Automated Message')
		AND (C.reference_doctype = %(doctype)s AND C.reference_name = %(name)s)
		{conditions}
	""".format(
		fields=fields, conditions=conditions
	)

	# communications linked in Timeline Links
	part2 = """
		SELECT {fields}
		FROM `tabCommunication` as C
		INNER JOIN `tabCommunication Link` ON C.name=`tabCommunication Link`.parent
		WHERE C.communication_type IN ('Communication', 'Feedback', 'Automated Message')
		AND `tabCommunication Link`.link_doctype = %(doctype)s AND `tabCommunication Link`.link_name = %(name)s
		{conditions}
	""".format(
		fields=fields, conditions=conditions
	)

	communications = frappe.db.sql(
		"""
		SELECT *
		FROM (({part1}) UNION ({part2})) AS combined
		{group_by}
		ORDER BY creation DESC
		LIMIT %(limit)s
		OFFSET %(start)s
	""".format(
			part1=part1, part2=part2, group_by=(group_by or "")
		),
		dict(doctype=doctype, name=name, start=frappe.utils.cint(start), limit=limit),
		as_dict=as_dict,
	)

	return communications


def get_assignments(dt, dn):
	return frappe.get_all(
		"ToDo",
		fields=["name", "allocated_to as owner", "description", "status"],
		filters={
			"reference_type": dt,
			"reference_name": dn,
			"status": ("not in", ("Cancelled", "Closed")),
			"allocated_to": ("is", "set"),
		},
	)


@frappe.whitelist()
def get_badge_info(doctypes, filters):
	filters = json.loads(filters)
	doctypes = json.loads(doctypes)
	filters["docstatus"] = ["!=", 2]
	out = {}
	for doctype in doctypes:
		out[doctype] = frappe.db.get_value(doctype, filters, "count(*)")

	return out


def run_onload(doc):
	doc.set("__onload", frappe._dict())
	doc.run_method("onload")


def get_view_logs(doctype, docname):
	"""get and return the latest view logs if available"""
	logs = []
	if hasattr(frappe.get_meta(doctype), "track_views") and frappe.get_meta(doctype).track_views:
		view_logs = frappe.get_all(
			"View Log",
			filters={
				"reference_doctype": doctype,
				"reference_name": docname,
			},
			fields=["name", "creation", "owner"],
			order_by="creation desc",
		)

		if view_logs:
			logs = view_logs
	return logs


def get_tags(doctype, name):
	tags = [
		tag.tag
		for tag in frappe.get_all(
			"Tag Link", filters={"document_type": doctype, "document_name": name}, fields=["tag"]
		)
	]

	return ",".join(tags)


def get_document_email(doctype, name):
	email = get_automatic_email_link()
	if not email:
		return None

	email = email.split("@")
	return f"{email[0]}+{quote(doctype)}+{quote(cstr(name))}@{email[1]}"


def get_automatic_email_link():
	return frappe.db.get_value(
		"Email Account", {"enable_incoming": 1, "enable_automatic_linking": 1}, "email_id"
	)


def get_additional_timeline_content(doctype, docname):
	contents = []
	hooks = frappe.get_hooks().get("additional_timeline_content", {})
	methods_for_all_doctype = hooks.get("*", [])
	methods_for_current_doctype = hooks.get(doctype, [])

	for method in methods_for_all_doctype + methods_for_current_doctype:
		contents.extend(frappe.get_attr(method)(doctype, docname) or [])

	return contents


def set_link_titles(doc):
	link_titles = {}
	link_titles.update(get_title_values_for_link_and_dynamic_link_fields(doc))
	link_titles.update(get_title_values_for_table_and_multiselect_fields(doc))

	send_link_titles(link_titles)


def get_title_values_for_link_and_dynamic_link_fields(doc, link_fields=None):
	link_titles = {}

	if not link_fields:
		meta = frappe.get_meta(doc.doctype)
		link_fields = meta.get_link_fields() + meta.get_dynamic_link_fields()

	for field in link_fields:
		if not doc.get(field.fieldname):
			continue

		doctype = field.options if field.fieldtype == "Link" else doc.get(field.options)

		meta = frappe.get_meta(doctype)
		if not meta or not (meta.title_field and meta.show_title_field_in_link):
			continue

		link_title = frappe.db.get_value(
			doctype, doc.get(field.fieldname), meta.title_field, cache=True, order_by=None
		)
		link_titles.update({doctype + "::" + doc.get(field.fieldname): link_title})

	return link_titles


def get_title_values_for_table_and_multiselect_fields(doc, table_fields=None):
	link_titles = {}

	if not table_fields:
		meta = frappe.get_meta(doc.doctype)
		table_fields = meta.get_table_fields()

	for field in table_fields:
		if not doc.get(field.fieldname):
			continue

		for value in doc.get(field.fieldname):
			link_titles.update(get_title_values_for_link_and_dynamic_link_fields(value))

	return link_titles


def send_link_titles(link_titles):
	"""Append link titles dict in `frappe.local.response`."""
	if "_link_titles" not in frappe.local.response:
		frappe.local.response["_link_titles"] = {}

	frappe.local.response["_link_titles"].update(link_titles)


def update_user_info(docinfo):
	for d in docinfo.communications:
		frappe.utils.add_user_info(d.sender, docinfo.user_info)

	for d in docinfo.shared:
		frappe.utils.add_user_info(d.user, docinfo.user_info)

	for d in docinfo.assignments:
		frappe.utils.add_user_info(d.owner, docinfo.user_info)

	for d in docinfo.views:
		frappe.utils.add_user_info(d.owner, docinfo.user_info)


@frappe.whitelist()
def get_user_info_for_viewers(users):
	user_info = {}
	for user in json.loads(users):
		frappe.utils.add_user_info(user, user_info)

	return user_info


def leave_application_list(user):
	"""
		Filter leave application list based on permision
	"""
	
	if frappe.session.user in ["Administrator"]:
		return

	if has_super_user_role(frappe.session.user):
		return

	if not user: user = frappe.session.user
	try:
		supervisor = frappe.cache().get_value(frappe.session.user).employee
		
		roles = [i.role for i in frappe.db.sql("SELECT role FROM `tabONEFM Document Access Roles Detail` where parentfield = 'document_access_roles'", as_dict=1)]
		has_roles = any([item in roles for item in frappe.get_roles(frappe.db.get_value('Employee', supervisor, 'user_id'))])
		if has_roles:
			return
		return "(employee = '{supervisor}')".format(supervisor=supervisor)
	except AttributeError:
		employee = frappe.get_value("Employee",{'user_id':frappe.session.user})
		if employee:

			frappe.cache().set_value(frappe.session.user,frappe._dict({'employee':employee}))
			roles = [i.role for i in frappe.db.sql("SELECT role FROM `tabONEFM Document Access Roles Detail` where parentfield = 'document_access_roles'    ", as_dict=1)]
			has_roles = any([item in roles for item in frappe.get_roles(frappe.db.get_value('Employee', employee, 'user_id'))])
			if has_roles:
				return
			return "(employee = '{employee}')".format(employee=employee)





# ---------------------------------------------------------------------------
# Employee record access (WI-005808)
#
# Visibility rules for Leave Application, Attendance Request and Shift Permission.
# A user sees a record when: it is their own, it belongs to someone in their reporting
# tree, on a site / Active shift / project they supervise, they are the named approver or
# handler, the record is assigned to them, or they created it. Administrator, System Manager,
# has_super_user_role and the Document Access Roles see everything.
#
# This lives here and not in a one_fm/permissions/ package because a package of that name
# would shadow this module and break every one_fm.permissions.* hook path.
# ---------------------------------------------------------------------------

# Named approver / handler fields per doctype (rule 6). "employee" fields hold an Employee
# id and are compared to the user's Employee; "user" fields hold a User id.
EMPLOYEE_RECORD_APPROVER_FIELDS = {
	"Leave Application": {"employee": [], "user": ["leave_approver", "reliever_user_id"]},
	"Attendance Request": {"employee": ["approver"], "user": ["approver_user"]},
	"Shift Permission": {"employee": ["shift_supervisor"], "user": ["approver_user_id"]},
}


def _employee_access_cache():
	"""Per-request memo on frappe.local (not Redis) so hierarchy changes apply at once."""
	cache = getattr(frappe.local, "employee_record_access_cache", None)
	if cache is None:
		cache = {}
		frappe.local.employee_record_access_cache = cache
	return cache


def clear_employee_record_access_cache():
	frappe.local.employee_record_access_cache = {}


def _get_user_employee(user):
	cache = _employee_access_cache()
	key = ("employee", user)
	if key not in cache:
		cache[key] = frappe.db.get_value("Employee", {"user_id": user}, "name")
	return cache[key]


def get_reporting_subtree(employee):
	"""
		Return a list containing the given employee plus every direct and indirect
		report, resolved by walking the `reports_to` field level by level.

		This does not rely on the nested-set (lft/rgt) columns, which are not kept in
		sync on this database. Cycles (e.g. an employee reporting to themselves) are
		handled by only expanding employees we have not already seen.
	"""
	subtree = {employee}
	frontier = [employee]

	while frontier:
		direct_reports = frappe.get_all(
			"Employee",
			filters={"reports_to": ["in", frontier]},
			pluck="name",
		)
		frontier = [emp for emp in direct_reports if emp not in subtree]
		subtree.update(frontier)

	return list(subtree)


def has_full_access(user=None):
	"""True when the user is exempt from the employee record restriction."""
	user = user or frappe.session.user

	if user in ("Administrator", "administrator"):
		return True

	user_roles = frappe.get_roles(user)
	if "System Manager" in user_roles:
		return True

	if has_super_user_role(user):
		return True

	document_access_roles = frappe.get_all(
		"ONEFM Document Access Roles Detail",
		filters={"parentfield": "document_access_roles"},
		pluck="role",
	)
	return any(role in document_access_roles for role in user_roles)


def get_visible_employees(user=None):
	"""
		Employees whose records the user may see (rules 1 to 5): themselves, their reporting
		tree, staff on sites they supervise, staff on Active shifts they supervise and staff on
		projects they manage. Empty when the user has no Employee.
	"""
	user = user or frappe.session.user
	cache = _employee_access_cache()
	key = ("visible", user)
	if key in cache:
		return cache[key]

	employee = _get_user_employee(user)
	if not employee:
		cache[key] = []
		return cache[key]

	visible = set(get_reporting_subtree(employee))

	sites = frappe.get_all("Operations Site", filters={"site_supervisor": employee}, pluck="name")
	if sites:
		visible.update(frappe.get_all("Employee", filters={"site": ["in", sites]}, pluck="name"))

	shift_parents = frappe.get_all(
		"Operations Shift Supervisor",
		filters={"parenttype": "Operations Shift", "supervisor": employee},
		parent_doctype="Operations Shift",
		pluck="parent",
	)
	shifts = []
	if shift_parents:
		shifts = frappe.get_all(
			"Operations Shift",
			filters={"name": ["in", shift_parents], "status": "Active"},
			pluck="name",
		)
	if shifts:
		visible.update(frappe.get_all("Employee", filters={"shift": ["in", shifts]}, pluck="name"))

	projects = frappe.get_all("Project", filters={"project_manager": employee}, pluck="name")
	if projects:
		visible.update(frappe.get_all("Employee", filters={"project": ["in", projects]}, pluck="name"))

	cache[key] = sorted(visible)
	return cache[key]


def get_permission_query_conditions(user, doctype):
	"""
		SQL condition limiting a list query of `doctype` to the records the user may see.
		Empty string means no restriction. Every value is escaped with frappe.db.escape.
	"""
	user = user or frappe.session.user
	if has_full_access(user):
		return ""

	table = "`tab" + doctype + "`"
	clauses = []

	employee = _get_user_employee(user)
	visible = get_visible_employees(user)
	if visible:
		clauses.append(
			table + ".`employee` in (" + ", ".join(frappe.db.escape(emp) for emp in visible) + ")"
		)

	approver_fields = EMPLOYEE_RECORD_APPROVER_FIELDS.get(doctype, {})
	if employee:
		for fieldname in approver_fields.get("employee", []):
			clauses.append(table + ".`" + fieldname + "` = " + frappe.db.escape(employee))
	for fieldname in approver_fields.get("user", []):
		clauses.append(table + ".`" + fieldname + "` = " + frappe.db.escape(user))

	# Rule 7: the record is assigned to the user (_assign holds a JSON list of users)
	clauses.append(table + ".`_assign` like " + frappe.db.escape('%"' + user + '"%'))

	# Rule 8: the user created the record (keeps Shift Permission's if_owner access and
	# records a supervisor entered on behalf of someone outside their tree)
	clauses.append(table + ".`owner` = " + frappe.db.escape(user))

	return "(" + " or ".join(clauses) + ")"


def has_permission(doc, ptype=None, user=None):
	"""
		Document level counterpart of get_permission_query_conditions, so a restricted record
		cannot be opened by URL. None defers to the framework (full access users and new docs).
	"""
	user = user or frappe.session.user
	if has_full_access(user):
		return None

	if ptype == "create" or doc.is_new() or doc.get("__islocal"):
		return None

	# Rule 8: the user created the record
	if doc.get("owner") == user:
		return True

	employee = _get_user_employee(user)
	if doc.get("employee") and doc.get("employee") in get_visible_employees(user):
		return True

	approver_fields = EMPLOYEE_RECORD_APPROVER_FIELDS.get(doc.doctype, {})
	if employee:
		for fieldname in approver_fields.get("employee", []):
			if doc.get(fieldname) == employee:
				return True
	for fieldname in approver_fields.get("user", []):
		if doc.get(fieldname) == user:
			return True

	try:
		assigned = json.loads(doc.get("_assign") or "[]")
	except (TypeError, ValueError):
		assigned = []
	return user in assigned


def leave_application_query(user=None):
	return get_permission_query_conditions(user, "Leave Application")


def attendance_request_query(user=None):
	return get_permission_query_conditions(user, "Attendance Request")


def shift_permission_query(user=None):
	return get_permission_query_conditions(user, "Shift Permission")


def leave_application_has_permission(doc, ptype=None, user=None):
	return has_permission(doc, ptype, user)


def attendance_request_has_permission(doc, ptype=None, user=None):
	return has_permission(doc, ptype, user)


def shift_permission_has_permission(doc, ptype=None, user=None):
	return has_permission(doc, ptype, user)






def warehouse_list(user):
    """
        Filter Warehouse list based on permision
    """
    if not user: user = frappe.session.user
    user_roles = set(frappe.get_roles(user))
    role_list = [item['role'] for item in frappe.get_all("Warehouse Full Access Role", fields = ['role'], filters = {'parenttype': 'Additional Stock Settings'})]

    has_matching_role = any(role in user_roles for role in role_list)

    if not has_matching_role:
        session_user_employee = frappe.db.get_value('Employee', {'user_id': frappe.session.user}, 'name')
        if session_user_employee:
            return "`tabWarehouse`.`one_fm_store_keeper` = '{0}'".format(session_user_employee)
    return ""


@frappe.whitelist(methods=["POST"])
def update_wiki_page(name: str, new: bool | str = False, **kwargs: str | bool | None):
    """Check Wiki Page Write, or Create for a new page, before the wiki editor saves a change."""
    if frappe.utils.sbool(new):
        frappe.has_permission("Wiki Page", "create", throw=True)
    else:
        frappe.has_permission("Wiki Page", "write", doc=name, throw=True)
    from wiki.wiki.doctype.wiki_page.wiki_page import update

    return frappe.call(update, name=name, new=new, **kwargs)


def gate_wiki_editor(context):
    """Block the wiki editor and hide its Edit Page and New Page buttons without Wiki Page Write or Create."""
    doc = context.get("doc")
    if not doc or doc.doctype != "Wiki Page":
        return
    can_edit = frappe.has_permission("Wiki Page", "write", doc=doc)
    can_create = frappe.has_permission("Wiki Page", "create")
    edit_blocked = frappe.form_dict.get("editWiki") and not can_edit
    new_blocked = frappe.form_dict.get("newWiki") and not can_create
    if edit_blocked or new_blocked:
        if frappe.session.user == "Guest":
            doc.redirect_to_login("edit")
        raise frappe.PermissionError(_("You are not permitted to edit or create Wiki Pages"))
    hidden = [button for button, allowed in ((".edit-wiki-btn", can_edit), (".add-wiki-btn", can_create)) if not allowed]
    if hidden:
        context.colocated_css = (context.colocated_css or "") + ", ".join(hidden) + " { display: none !important; }"
