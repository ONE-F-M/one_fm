# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Preparation Scheduler process runs as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, add_months, get_first_day, getdate, today

SCRIPTS = {
	"Preparation Scheduler - Check Creation Day": """# The monthly renewal batch is made on this day of the month (live job: the 24th at 06:15).
# A month shorter than the day uses its last day.
CREATION_DAY = 24

today = frappe.utils.getdate(frappe.utils.today())
last_day = frappe.utils.getdate(frappe.utils.get_last_day(today)).day
result["is_creation_day"] = today.day == min(CREATION_DAY, last_day)
""",
	"Preparation Scheduler - Select Employees Due": """# Employees whose residency expires next month: Active and under company residency,
# oldest expiry first (the row order of the batch).
# Also finds the renewal batch this scheduler already made this month. The timer runs as
# its own user, so batches made by hand by the GR team do not count.
today = frappe.utils.getdate(frappe.utils.today())
first_day = frappe.utils.get_first_day(frappe.utils.add_months(today, 1))
last_day = frappe.utils.get_last_day(first_day)

employees = frappe.get_all(
	"Employee",
	filters={
		"residency_expiry_date": ["between", [first_day, last_day]],
		"status": "Active",
		"under_company_residency": 1,
	},
	fields=["name", "one_fm_nationality", "relieving_date"],
	order_by="residency_expiry_date asc",
)

result["employees"] = [
	{
		"employee": e.name,
		"kuwaiti": e.one_fm_nationality == "Kuwaiti",
		"relieving_date": str(e.relieving_date) if e.relieving_date else None,
	}
	for e in employees
]
result["due_count"] = len(employees)
result["existing_batch"] = frappe.db.get_value(
	"Preparation",
	{
		"category": "Renewal",
		"owner": frappe.session.user,
		"docstatus": ["<", 2],
		"creation": [">=", frappe.utils.get_first_day(today)],
	},
	"name",
) or ""
""",
	"Preparation Scheduler - Create Renewal Preparation": """# Makes the Renewal batch for next month's expiries. Row Action:
#   Kuwaiti -> Renewal (Kuwaiti)
#   expat with a relieving date -> Extension for 3 Months
#   other expats -> Renewal Expat
# The fees are filled by the Preparation itself on save. The Preparation Lifecycle map starts
# on this insert. A retry finds the batch this run already made and does not make a second.
existing = frappe.db.get_value(
	"Preparation",
	{
		"category": "Renewal",
		"owner": frappe.session.user,
		"docstatus": ["<", 2],
		"creation": [">=", frappe.utils.get_first_day(frappe.utils.today())],
	},
	"name",
)

if existing:
	result["preparation"] = existing
else:
	preparation = frappe.new_doc("Preparation")
	preparation.category = "Renewal"
	preparation.posting_date = frappe.utils.nowdate()
	for e in task_data.get("employees") or []:
		row = {"employee": e["employee"], "relieving_date": e["relieving_date"]}
		if e["kuwaiti"]:
			row["renewal_or_extend"] = "Renewal (Kuwaiti)"
		elif e["relieving_date"]:
			row["renewal_or_extend"] = "Extension"
			row["no_of_months"] = "3 Months"
		else:
			row["renewal_or_extend"] = "Renewal Expat"
		preparation.append("preparation_record", row)
	preparation.insert()
	result["preparation"] = preparation.name
""",
	"Preparation Scheduler - Notify HR User": """# Tells the batch's HR User (set from Hiring Settings on save) to fill the Renewal or Extend
# column. In-app notification only, as before. Sent once per batch, so a retry does not repeat it.
preparation = task_data.get("preparation")
hr_user = frappe.db.get_value("Preparation", preparation, "hr_user") if preparation else None
subject = "Preparation Record has been created"

if hr_user and not frappe.db.exists(
	"Notification Log",
	{"for_user": hr_user, "document_type": "Preparation", "document_name": preparation, "subject": subject},
):
	link = frappe.utils.get_url("/app/preparation/" + preparation)
	frappe.get_doc({
		"doctype": "Notification Log",
		"subject": subject,
		"email_content": "<p>Kindly, Check and Fill The Renewal and Extend Field for Employees whose Residency Will Expire in the Following month <a href='{0}'>{1}</a></p>".format(link, preparation),
		"for_user": hr_user,
		"from_user": frappe.session.user,
		"document_type": "Preparation",
		"document_name": preparation,
	}).insert()

result["hr_notified"] = bool(hr_user)
""",
}


def run(script_name, on=None, **task_data):
	"""Run a script the way the Processa engine runs a timer step and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": None,
		"task_data": task_data,
		"result": result,
		"context_doctype": None,
		"context_docname": None,
	}
	if on:
		with patch("frappe.utils.today", return_value=on):
			exec(SCRIPTS[script_name], namespace)
	else:
		exec(SCRIPTS[script_name], namespace)
	return result


def clear_this_months_batches():
	"""Hand this month's Administrator Renewal batches to another owner so a run starts clean."""
	for name in frappe.get_all(
		"Preparation",
		filters={"category": "Renewal", "owner": "Administrator", "creation": [">=", get_first_day(today())]},
		pluck="name",
	):
		frappe.db.set_value("Preparation", name, "owner", "Guest", update_modified=False)


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


class TestCheckCreationDay(FrappeTestCase):
	def test_only_the_creation_day_passes(self):
		self.assertTrue(run("Preparation Scheduler - Check Creation Day", on="2027-01-24")["is_creation_day"])
		self.assertFalse(run("Preparation Scheduler - Check Creation Day", on="2027-01-23")["is_creation_day"])

	def test_a_shorter_month_uses_its_last_day(self):
		body = SCRIPTS["Preparation Scheduler - Check Creation Day"]
		with patch.dict(SCRIPTS, {"Preparation Scheduler - Check Creation Day": body.replace("CREATION_DAY = 24", "CREATION_DAY = 31")}):
			self.assertTrue(run("Preparation Scheduler - Check Creation Day", on="2027-02-28")["is_creation_day"])
			self.assertFalse(run("Preparation Scheduler - Check Creation Day", on="2027-02-27")["is_creation_day"])


class TestSelectEmployeesDue(FrappeTestCase):
	def test_lists_next_months_active_company_residents_by_expiry(self):
		names = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name", limit=5)
		if len(names) < 5:
			self.skipTest("Needs five Active employees")
		due_late, due_early, left, outside, this_month = names
		next_month = get_first_day(add_months(getdate(today()), 1))
		values = {
			due_late: {"residency_expiry_date": add_days(next_month, 20)},
			due_early: {"residency_expiry_date": add_days(next_month, 2)},
			left: {"residency_expiry_date": add_days(next_month, 5), "status": "Left"},
			outside: {"residency_expiry_date": add_days(next_month, 5), "under_company_residency": 0},
			this_month: {"residency_expiry_date": add_days(next_month, -1)},
		}
		for name, fields in values.items():
			frappe.db.set_value("Employee", name, {"under_company_residency": 1, "status": "Active", **fields}, update_modified=False)

		listed = [e["employee"] for e in run("Preparation Scheduler - Select Employees Due")["employees"]]

		self.assertLess(listed.index(due_early), listed.index(due_late))
		for name in (left, outside, this_month):
			self.assertNotIn(name, listed)

	def test_existing_batch_is_this_schedulers_batch_of_this_month(self):
		clear_this_months_batches()
		self.assertEqual(run("Preparation Scheduler - Select Employees Due")["existing_batch"], "")

		batch = frappe.new_doc("Preparation")
		batch.update({"category": "Renewal", "name": "PRE-SCHED-TEST-" + frappe.generate_hash(length=6)})
		batch.db_insert()
		self.assertEqual(run("Preparation Scheduler - Select Employees Due")["existing_batch"], batch.name)

		frappe.db.set_value("Preparation", batch.name, "owner", "Guest", update_modified=False)
		self.assertEqual(run("Preparation Scheduler - Select Employees Due")["existing_batch"], "")


class TestCreateRenewalPreparation(FrappeTestCase):
	def employees(self):
		kuwaiti = frappe.db.get_value("Employee", {"status": "Active", "one_fm_nationality": "Kuwaiti"}, "name")
		expats = frappe.get_all(
			"Employee", filters={"status": "Active", "one_fm_nationality": ["!=", "Kuwaiti"]}, pluck="name", limit=2
		)
		if not kuwaiti or len(expats) < 2:
			self.skipTest("Needs one Kuwaiti and two expat Active employees")
		return [
			{"employee": kuwaiti, "kuwaiti": True, "relieving_date": None},
			{"employee": expats[0], "kuwaiti": False, "relieving_date": add_days(today(), 60)},
			{"employee": expats[1], "kuwaiti": False, "relieving_date": None},
		]

	def test_the_batch_takes_each_rows_action_and_a_retry_reuses_it(self):
		clear_this_months_batches()
		employees = self.employees()

		name = run("Preparation Scheduler - Create Renewal Preparation", employees=employees)["preparation"]

		preparation = frappe.get_doc("Preparation", name)
		self.assertEqual(preparation.category, "Renewal")
		self.assertTrue(preparation.name.startswith("PRE-REN-"), preparation.name)
		self.assertEqual(preparation.docstatus, 0)
		rows = {r.employee: r for r in preparation.preparation_record}
		self.assertEqual(rows[employees[0]["employee"]].renewal_or_extend, "Renewal (Kuwaiti)")
		self.assertEqual(rows[employees[1]["employee"]].renewal_or_extend, "Extension")
		self.assertEqual(rows[employees[1]["employee"]].no_of_months, "3 Months")
		self.assertEqual(rows[employees[2]["employee"]].renewal_or_extend, "Renewal Expat")

		self.assertEqual(run("Preparation Scheduler - Create Renewal Preparation", employees=employees)["preparation"], name)


class TestNotifyHRUser(FrappeTestCase):
	def batch(self, hr_user):
		batch = frappe.new_doc("Preparation")
		batch.update({"category": "Renewal", "name": "PRE-SCHED-TEST-" + frappe.generate_hash(length=6), "hr_user": hr_user})
		batch.db_insert()
		return batch.name

	def logs(self, name):
		return frappe.db.count("Notification Log", {"document_type": "Preparation", "document_name": name})

	def test_the_hr_user_is_told_once(self):
		name = self.batch("Administrator")
		self.assertTrue(run("Preparation Scheduler - Notify HR User", preparation=name)["hr_notified"])
		self.assertTrue(run("Preparation Scheduler - Notify HR User", preparation=name)["hr_notified"])
		self.assertEqual(self.logs(name), 1)
		self.assertEqual(frappe.db.get_value("Notification Log", {"document_name": name}, "for_user"), "Administrator")

	def test_no_hr_user_means_not_notified(self):
		name = self.batch(None)
		self.assertFalse(run("Preparation Scheduler - Notify HR User", preparation=name)["hr_notified"])
		self.assertEqual(self.logs(name), 0)
