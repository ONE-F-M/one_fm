# Copyright (c) 2026, ONE FM and contributors
# See license.txt

from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, now_datetime, today

from one_fm.api import dashboard_utils as desk_dashboard
from one_fm.api.mobile import Leave_application as mobile_leave
from one_fm.api.mobile import legal as mobile_legal
from one_fm.api.mobile import task_management
from one_fm.api.v1 import dashboard_utils as v1_dashboard
from one_fm.api.v1 import leave_application as v1_leave
from one_fm.api.v1 import legal as v1_legal
from one_fm.api.v2 import dashboard_utils as v2_dashboard
from one_fm.api.v2 import leave_application as v2_leave
from one_fm.api.v2 import legal as v2_legal
from one_fm.api.v2 import uniform_request
from one_fm.legal.doctype.penalty_issuance.penalty_issuance import get_current_penalty_location
from one_fm.one_fm.doctype.item_request.item_request import get_data
from one_fm.one_fm.doctype.purchase_request.purchase_request import get_sites
from one_fm.www.knowledge_base.kbcategory import index as category_page
from one_fm.www.knowledge_base.kbcategory.kbsubcategory import index as subcategory_page
from one_fm.www.knowledge_base.kbcategory.kbsubcategory.kbdetail import index as article_page
from one_fm.www.knowledge_base.search import index as search_page

ISSUER = "lookup-issuer@example.com"
OUTSIDER = "lookup-outsider@example.com"
PREFIX = "Lookup Test"
QUOTE = 'x" OR "1"="1'

REWRITTEN = [
	"api/dashboard_utils.py",
	"api/v1/dashboard_utils.py",
	"api/v2/dashboard_utils.py",
	"api/mobile/legal.py",
	"api/v1/legal.py",
	"api/v2/legal.py",
	"api/mobile/Leave_application.py",
	"api/mobile/task_management.py",
	"api/v2/uniform_request.py",
	"one_fm/doctype/item_request/item_request.py",
	"one_fm/doctype/purchase_request/purchase_request.py",
	"one_fm/doctype/gp_letter_request/gp_letter_request.py",
	"www/knowledge_base/api.py",
	"www/knowledge_base/search/index.py",
	"www/knowledge_base/kbcategory/index.py",
	"www/knowledge_base/kbcategory/kbsubcategory/index.py",
	"www/knowledge_base/kbcategory/kbsubcategory/kbdetail/index.py",
]


def _seed(doctype, name, **values):
	"""Insert a bare row: these lookups only read, so controller validation is not needed."""
	doc = frappe.get_doc({"doctype": doctype, "name": f"{PREFIX} {name}", **values})
	doc.db_insert()
	return doc.name


def _user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	# inserted directly: saving the User applies the site's role rules and drops these
	for role in set(roles) - set(frappe.get_all("Has Role", {"parent": email}, pluck="role")):
		_seed("Has Role", f"{email} {role}", parent=email, parenttype="User", parentfield="roles", role=role)
	frappe.clear_cache(user=email)


def _call(method, *args):
	frappe.local.response = frappe._dict()
	result = method(*args)
	return result if result is not None else frappe.local.response


class TestApiLookupSecurity(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# error logging runs site automation that is not under test
		log_error = patch("frappe.log_error")
		log_error.start()
		cls.addClassCleanup(log_error.stop)

		cls.department = _seed("Department", "Department", department_name=PREFIX)
		cls.employee = _seed(
			"Employee",
			"Issuer",
			employee_name=PREFIX,
			employee_id="LKP-1",
			user_id=ISSUER,
			status="Active",
			department=cls.department,
			designation="Guard",
		)
		cls.other = _seed("Employee", "Outsider", employee_id="LKP-2", user_id=OUTSIDER, status="Active")
		# ERPNext drops the Employee role from a user with no Employee row, so users come second
		_user(ISSUER, ["Employee", "HR User", "Penalty Issuer", "Purchase User"])
		_user(OUTSIDER, ["Employee"])
		_seed(
			"Department Approver",
			"Approver",
			parent=cls.department,
			parenttype="Department",
			parentfield="leave_approvers",
			approver=ISSUER,
		)

		location = _seed("Location", "Location", location_name=PREFIX, latitude=29.0, longitude=48.0)
		site = _seed("Operations Site", "Site", site_location=location, project=PREFIX)
		cls.active_shift = _seed("Operations Shift", "Active", site=site, project=PREFIX, status="Active")
		cls.idle_shift = _seed("Operations Shift", "Idle", site=site, project=PREFIX, status="Inactive")
		shift_type = _seed("Shift Type", "Type", start_time="08:00:00", end_time="16:00:00")
		_seed(
			"Shift Assignment",
			"Assignment",
			employee=cls.employee,
			employee_name=PREFIX,
			shift=cls.active_shift,
			shift_type=shift_type,
			site=site,
			start_date=today(),
			docstatus=1,
		)
		_seed(
			"Penalty",
			"Penalty",
			recipient_employee=cls.employee,
			workflow_state="Penalty Issued",
			penalty_issuance_time=add_days(now_datetime(), -2),
		)
		cls.penalty_type = _seed("Penalty Type", "Violation", penalty_name=PREFIX, penalty_name_arabic="test")

		cls.task = _seed("Task", "Task", subject=PREFIX, status="Open")
		_seed("ToDo", "Todo", reference_type="Task", reference_name=cls.task, owner=ISSUER, status="Open")

		_seed("Project Sites", "Site Row", parent=PREFIX, site=f"{PREFIX} Alpha", idx=1)

		cls.category = _seed("Help Category", "Category", category_name=PREFIX, published=1)
		cls.subcategory = _seed(
			"Help Category",
			"Sub",
			category_name=f"{PREFIX} Sub",
			category=cls.category,
			is_subcategory=1,
			published=1,
		)
		article = {"category": cls.category, "subcategory": cls.subcategory, "content": "lookupneedle body"}
		cls.published = _seed("Help Article", "Published", title=f"{PREFIX} Published", published=1, **article)
		cls.sibling = _seed("Help Article", "Sibling", title=f"{PREFIX} Sibling", published=1, **article)
		cls.draft = _seed("Help Article", "Draft", title=f"{PREFIX} Draft", published=0, **article)

	def setUp(self):
		frappe.local.form_dict = frappe._dict()

	def test_search_returns_published_articles_only(self):
		with self.set_user(ISSUER):
			found = sorted(row.name for row in search_page.paginate("lookupneedle", None).results)
			paged = sorted(row.name for row in search_page.paginate("lookupneedle", 1).results)
		self.assertEqual(found, [self.published, self.sibling])
		self.assertEqual(paged, found)

	def test_search_treats_quotes_as_text(self):
		with self.set_user(ISSUER):
			self.assertEqual(search_page.paginate('%" OR "1"="1', None).results, [])

	def test_category_pages(self):
		with self.set_user(ISSUER):
			frappe.local.form_dict.category = self.category
			context = category_page.get_context(frappe._dict())
			self.assertEqual([row.name for row in context.subcategory], [self.subcategory])
			frappe.local.form_dict.subcategory = self.subcategory
			context = subcategory_page.get_context(frappe._dict())
			names = sorted(row.name for row in context.articles)
			self.assertEqual(names, [self.published, self.sibling])
			frappe.local.form_dict.category = QUOTE
			self.assertEqual(category_page.get_context(frappe._dict()).subcategory, [])

	def test_article_page(self):
		with self.set_user(ISSUER):
			frappe.local.form_dict.article = self.published
			context = article_page.get_context(frappe._dict())
			self.assertEqual([row.name for row in context.related_article], [self.sibling])
			frappe.local.form_dict.article = self.draft
			self.assertRaises(frappe.DoesNotExistError, article_page.get_context, frappe._dict())

	def test_guest_cannot_search(self):
		with self.set_user("Guest"):
			frappe.local.form_dict.q = "lookupneedle"
			self.assertRaises(frappe.PermissionError, search_page.get_context, frappe._dict())

	def test_penalty_lookups_for_issuer(self):
		with self.set_user(ISSUER):
			for types in (
				_call(mobile_legal.get_penalty_types),
				_call(v1_legal.get_penalty_types).data,
				_call(v2_legal.get_penalty_types).data,
			):
				self.assertIn(self.penalty_type, [row["name"] for row in types])

			everything = [row["name"] for row in _call(mobile_legal.get_all_shifts)]
			self.assertIn(self.idle_shift, everything)
			self.assertIn(self.idle_shift, [row["name"] for row in _call(v2_legal.get_all_shifts).data])
			active = [row["name"] for row in _call(v1_legal.get_all_shifts).data]
			self.assertIn(self.active_shift, active)
			self.assertNotIn(self.idle_shift, active)

			roster = _call(v1_legal.get_shift_employee_list, self.active_shift, str(now_datetime())).data
			expected = {"name": self.employee, "employee_name": PREFIX, "designation": "Guard"}
			self.assertEqual(roster, [expected])

	def test_penalty_lookups_refuse_outsider(self):
		calls = [
			(mobile_legal.get_penalty_types,),
			(mobile_legal.get_all_shifts,),
			(v1_legal.get_penalty_types,),
			(v1_legal.get_all_shifts,),
			(v1_legal.get_shift_employee_list, self.active_shift, today()),
			(v2_legal.get_penalty_types,),
			(v2_legal.get_all_shifts,),
		]
		with self.set_user(OUTSIDER):
			for method, *args in calls:
				with self.subTest(method=f"{method.__module__}.{method.__name__}"):
					self.assertRaises(frappe.PermissionError, method, *args)

	def test_penalty_location_finds_the_shift_at_the_site(self):
		frappe.db.set_value("Operations Shift", self.active_shift, {"start_time": "00:00:00", "end_time": "23:59:59"})
		frappe.db.set_value("Operations Shift", self.idle_shift, {"start_time": None, "end_time": None})
		now = f"{today()} 12:00:00"
		with self.set_user(ISSUER):
			self.assertEqual(get_current_penalty_location("29.0,48.0", now)["shift"], self.active_shift)
			# the backslash and quote would end a hand-built string literal
			self.assertEqual(get_current_penalty_location("29.0,48.0", '\\" OR 1=1 -- '), "")
			self.assertRaises(
				frappe.ValidationError, get_current_penalty_location, "29.0) OR (1,48.0", now
			)
		with self.set_user(OUTSIDER):
			self.assertRaises(frappe.PermissionError, get_current_penalty_location, "29.0,48.0", now)

	def test_shift_dashboard_for_own_employee(self):
		with self.set_user(ISSUER):
			response = _call(v1_dashboard.get_employee_shift, self.employee)
			self.assertEqual(response.status_code, 201, response)
			self.assertEqual(response.data["penalties"], 1)
			self.assertEqual(_call(v2_dashboard.get_employee_shift, self.employee).data["penalties"], 1)
			self.assertEqual(desk_dashboard.get_employee_shift(self.employee)["data"]["penalties"], 1)

	def test_shift_dashboard_refuses_another_employee(self):
		with self.set_user(OUTSIDER):
			self.assertEqual(_call(v1_dashboard.get_employee_shift, self.employee).status_code, 403)
			self.assertEqual(_call(v2_dashboard.get_employee_shift, self.employee).status_code, 403)
			self.assertRaises(frappe.PermissionError, desk_dashboard.get_employee_shift, self.employee)

	def test_search_page_links_escape_the_search_text(self):
		payload = '"><script>alert(1)</script>'
		html = frappe.render_template(
			"one_fm/www/knowledge_base/search/index.html",
			{"categories": {}, "search_data": frappe._dict(results=[], prev=1, next=3, q=payload)},
		)
		self.assertNotIn(payload, html)
		self.assertEqual(html.count("q=%22%3E%3Cscript%3Ealert%281%29%3C/script%3E&page="), 2)

	def test_own_employee_without_hr_role_is_allowed(self):
		with self.set_user(OUTSIDER):
			self.assertIsNone(mobile_leave.fetch_leave_approver(self.other))
			self.assertNotEqual(_call(v1_dashboard.get_employee_shift, self.other).status_code, 403)

	def test_leave_filed_for_another_employee_finds_the_approver(self):
		with (
			patch.object(mobile_leave, "check_if_backdate_allowed", return_value=True),
			patch.object(mobile_leave, "proof_document_required_for_leave_type", return_value=False),
			patch.object(mobile_leave, "new_leave_application", return_value={}) as create,
			self.set_user(OUTSIDER),
		):
			_call(
				mobile_leave.create_new_leave_application,
				"LKP-1",
				today(),
				today(),
				"Annual Leave",
				"trip",
			)
		self.assertEqual(create.call_args.args[6], ISSUER)

	def test_bad_penalty_date_is_a_bad_request(self):
		with self.set_user(ISSUER):
			response = _call(v1_legal.get_shift_employee_list, self.active_shift, "abc")
		self.assertEqual(response.status_code, 400, response)

	def test_uniform_items_are_issued_ones_newest_first(self):
		for name, kind, days in (("Old", "Issue", -30), ("New", "Issue", -1), ("Back", "Return", 0)):
			uniform = _seed(
				"Employee Uniform",
				name,
				employee=self.other,
				type=kind,
				docstatus=1,
				issued_on=add_days(today(), days),
			)
			_seed("Employee Uniform Item", f"{name} Row", parent=uniform, item=f"{PREFIX} {name}")
		self.assertEqual(
			[row["item_code"] for row in uniform_request._issued_uniform_items(self.other)],
			[f"{PREFIX} New", f"{PREFIX} Old"],
		)

	def test_leave_approver(self):
		with self.set_user(ISSUER):
			self.assertEqual(mobile_leave.fetch_leave_approver(self.employee), ISSUER)
			# HR can look up another employee
			self.assertIsNone(mobile_leave.fetch_leave_approver(self.other))
		with self.set_user(OUTSIDER):
			self.assertRaises(frappe.PermissionError, mobile_leave.fetch_leave_approver, self.employee)

	def test_older_leave_approver_endpoints_check_the_employee(self):
		# who the approver is does not matter here, only who may ask
		for module, resolver, result in (
			(v1_leave, "get_approver_user", ISSUER),
			(v2_leave, "get_action_user", (ISSUER, None)),
		):
			with self.subTest(module=module.__name__), patch.object(module, resolver, return_value=result):
				with self.set_user(ISSUER):
					module.fetch_leave_approver(self.employee)
					module.fetch_leave_approver(self.other)  # HR can look up another employee
				with self.set_user(OUTSIDER):
					self.assertRaises(frappe.PermissionError, module.fetch_leave_approver, self.employee)

	def test_tasks_are_the_callers_own(self):
		if not frappe.db.has_column("Task", "site"):
			self.skipTest("this site has no Task.site field")
		with self.set_user(ISSUER):
			self.assertEqual([row.name for row in task_management.get_tasks()], [self.task])
		with self.set_user(OUTSIDER):
			self.assertEqual(list(task_management.get_tasks()), [])

	def test_uniform_items_of_employee_without_issues(self):
		self.assertEqual(uniform_request._issued_uniform_items(self.employee), [])

	def test_site_link_queries(self):
		args = ("Project Sites", PREFIX, "site", 0, 20)
		with self.set_user(ISSUER):
			self.assertEqual(list(get_data(*args, {"project_parent": PREFIX})), [(f"{PREFIX} Alpha",)])
			self.assertEqual(list(get_sites(*args, {"project": PREFIX})), [(f"{PREFIX} Alpha",)])
			with self.assertRaises(frappe.DataError):
				get_data("Project Sites", "", "site) OR 1=1 -- ", 0, 20, {})
		with self.set_user(OUTSIDER):
			self.assertRaises(frappe.PermissionError, get_sites, *args, {"project": PREFIX})
		with self.set_user("Guest"):
			self.assertRaises(frappe.PermissionError, get_data, *args, {"project_parent": PREFIX})

	def test_no_query_text_is_built(self):
		root = Path(frappe.get_app_path("one_fm"))
		for path in REWRITTEN:
			with self.subTest(path=path):
				self.assertNotIn("frappe.db.sql(", (root / path).read_text())
