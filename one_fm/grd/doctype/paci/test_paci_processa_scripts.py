# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the PACI Lifecycle and Civil ID Reminders processes run as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, now_datetime, today

SCRIPTS = {
	"Validate PACI Step": """# Checks the action taken on the PACI task before the process moves the record on.
# Sets result["step_valid"]; on False the process reopens the same task.
action = task_data.get("action")
state = doc.workflow_state
errors = []


def require(fieldname, label):
	if not doc.get(fieldname):
		errors.append(frappe._(label))


def check_completion():
	require("new_civil_id_expiry_date", "New Civil ID Expiry Date")
	# A civil ID opened by a Preparation completes only after its Residency.
	if doc.preparation and doc.employee and doc.category in ("Renewal", "New Application", "Transfer"):
		pending = frappe.db.get_value(
			"Residency",
			{"preparation": doc.preparation, "employee": doc.employee, "docstatus": ["!=", 2], "workflow_state": ["!=", "Completed"]},
			"name",
		)
		if pending:
			errors.append(frappe._("Residency {0} has to be completed first.").format(frappe.bold(pending)))


if state == "Draft":
	if action == "Save" and doc.category not in ("Renewal", "Transfer"):
		errors.append(frappe._("Save is for a Renewal or Transfer."))

elif state == "Pending by GR Operator":
	if action == "Done":
		# PACI charges nothing for some transactions; those leave by No Payment Required.
		if not doc.no_payment_required:
			require("upload_civil_id_payment", "Upload Payment Invoice")
		check_completion()
	elif action == "No Payment Required":
		if not doc.no_payment_required:
			errors.append(frappe._("Tick No Payment Required first."))
		check_completion()
	elif action in ("Update Address", "Update Photo") and doc.pro_user:
		errors.append(frappe._("A PRO User is set. Use {0} by PRO.").format(action))
	elif action in ("Update Address By PRO", "Update Photo by PRO") and not doc.pro_user:
		errors.append(frappe._("Set the PRO User first."))

elif state == "Pending by PRO" and action == "Submit":
	require("pro_user", "PRO User")
	require("paci_reference_number", "PACI Reference Number")

elif state == "Pending by PACI":
	if action == "Approve":
		check_completion()
	elif action == "Reject":
		require("paci_rejection_reason", "PACI Rejection Reason")

result["step_valid"] = not errors
if errors:
	frappe.msgprint(
		frappe._("The {0} action cannot be taken yet:").format(frappe.bold(action))
		+ "<ul>" + "".join("<li>{0}</li>".format(e) for e in errors) + "</ul>",
		title=frappe._("Missing Information"),
		indicator="red",
	)
""",
	"Complete PACI": """# Runs once the PACI is Completed. Records the new civil ID on the Employee, applies a Damj
# and opens a Draft salary Bank Account for the employee.
# Employee and Bank Account are written directly: the GR Operator has no access to either.
today = frappe.utils.today()
employee_updates = {"civil_id_expiry_date": doc.new_civil_id_expiry_date}

values = {"attach": doc.upload_civil_id, "issued_on": today, "valid_till": doc.new_civil_id_expiry_date}
row = frappe.db.exists("Employee Document", {"parent": doc.employee, "document_name": "Civil ID"})
if row:
	frappe.db.set_value("Employee Document", row, values)
else:
	last = frappe.db.get_value("Employee Document", {"parent": doc.employee, "parenttype": "Employee"}, "idx", order_by="idx desc") or 0
	frappe.get_doc({"doctype": "Employee Document", "parent": doc.employee, "parenttype": "Employee",
		"parentfield": "one_fm_employee_documents", "idx": last + 1, "document_name": "Civil ID", **values}).db_insert()

record_updates = {"paci_status": "Completed", "completed_on": today}
if doc.damj_is_applicable and doc.original_civil_id:
	employee_updates["one_fm_civil_id"] = doc.original_civil_id
	record_updates["civil_id"] = doc.original_civil_id
frappe.db.set_value("Employee", doc.employee, employee_updates)
frappe.db.set_value("PACI", doc.name, record_updates)

# Draft salary Bank Account, unless the employee already has one.
BANK = "National Bank of Kuwait"
if frappe.db.exists("Bank Account", {"party_type": "Employee", "party": doc.employee}):
	frappe.msgprint(frappe._("Bank account already exists for Employee ID {0}. Skipping duplicate creation.").format(doc.employee), indicator="orange")
else:
	account_name = frappe.db.get_value("Employee", doc.employee, "employee_name")
	name = account_name + " - " + BANK
	if frappe.db.exists("Bank Account", name):
		name = name + " - " + doc.employee
	now = frappe.utils.now_datetime()
	frappe.get_doc({
		"doctype": "Bank Account", "name": name, "account_name": account_name, "bank": BANK,
		"party_type": "Employee", "party": doc.employee,
		"onboard_employee": frappe.db.get_value("Onboard Employee", {"employee": doc.employee, "workflow_state": ["!=", "Cancelled"]}, "name"),
		"owner": frappe.session.user, "modified_by": frappe.session.user, "creation": now, "modified": now, "docstatus": 0,
	}).db_insert()
	result["bank_account"] = name
""",
	"Find PACI Records Due For Apply Reminder": """# Pick the Renewal and Transfer PACI records waiting to be applied for and the one reminder each group gets in this run.
# A record with a Payment Date is already applied for; the Hawiyati reminder covers it.
GROUPS = (("Renewal", "default_grd_operator"), ("Transfer", "default_grd_operator_transfer"))
emails_enabled = bool(frappe.db.get_single_value("ONEFM General Setting", "enable_scheduler_event_emails"))
supervisor = frappe.db.get_single_value("HR Settings", "default_grd_supervisor")

reminders = []
for category, operator_field in GROUPS if emails_enabled else ():
    records = frappe.get_all(
        "PACI",
        filters={
            "date_of_application": ["<=", frappe.utils.today()],
            "workflow_state": "Pending by GR Operator",
            "category": category,
            "payment_date": ["is", "not set"],
        },
        fields=["name", "civil_id", "reminder_grd_operator", "reminder_grd_operator_again"],
        order_by="name asc",
    )
    third = [record for record in records if record.reminder_grd_operator_again]
    second = [record for record in records if record.reminder_grd_operator and not record.reminder_grd_operator_again]
    first = [record for record in records if not record.reminder_grd_operator and not record.reminder_grd_operator_again]
    # One reminder per group per run: the highest one that has records.
    if third:
        tier, due, mark_field, cc = "Third Reminder", third, None, supervisor
    elif second:
        tier, due, mark_field, cc = "Second Reminder", second, "reminder_grd_operator_again", None
    else:
        tier, due, mark_field, cc = "First Reminder", first, "reminder_grd_operator", None
    if due:
        reminders.append(
            {
                "category": category,
                "tier": tier,
                "operator": frappe.db.get_single_value("HR Settings", operator_field),
                "cc": cc,
                "mark_field": mark_field,
                "records": [{"name": record.name, "civil_id": record.civil_id} for record in due],
            }
        )

result["emails_enabled"] = emails_enabled
result["apply_reminders"] = reminders
""",
	"Find PACI Records Missing Hawiyati": """# List the Renewal and Transfer PACI records paid at least 2 days ago with no Hawiyati uploaded.
GROUPS = (("Renewal", "default_grd_operator"), ("Transfer", "default_grd_operator_transfer"))
DAYS_AFTER_PAYMENT = 2
supervisor = frappe.db.get_single_value("HR Settings", "default_grd_supervisor")

reminders = []
for category, operator_field in GROUPS if emails_enabled else ():
    records = frappe.get_all(
        "PACI",
        filters=[
            ["category", "=", category],
            ["workflow_state", "=", "Pending by GR Operator"],
            ["upload_hawiyati", "is", "not set"],
            # An empty Payment Date also passes "<", so it is excluded by name.
            ["payment_date", "is", "set"],
            ["payment_date", "<", frappe.utils.add_days(frappe.utils.today(), 1 - DAYS_AFTER_PAYMENT)],
        ],
        fields=["name", "civil_id"],
        order_by="name asc",
    )
    if records:
        reminders.append(
            {
                "category": category,
                "operator": frappe.db.get_single_value("HR Settings", operator_field),
                "cc": supervisor,
                "records": [dict(record) for record in records],
            }
        )

result["hawiyati_reminders"] = reminders
""",
	"Send Apply Reminders To GRD Operator": """# Email each group's apply reminder to its GRD operator, then mark the records a first or second reminder covered.
PACI = frappe.qb.DocType("PACI")
errors = []
sent = []
for reminder in apply_reminders:
    title = f"{reminder['tier']}: Apply for {reminder['category']} PACI"
    try:
        if not reminder["operator"]:
            frappe.throw(f"No GRD operator is set in HR Settings for {reminder['category']} PACI, so the reminder was not sent.")
        links = "".join(
            "<li><a href='{0}'>{1}</a></li>".format(
                frappe.utils.get_url_to_form("PACI", record["name"]),
                frappe.utils.escape_html(record["civil_id"] or record["name"]),
            )
            for record in reminder["records"]
        )
        frappe.sendmail(
            recipients=[reminder["operator"]],
            cc=[reminder["cc"]] if reminder["cc"] else None,
            subject=title,
            message=f"<p>{reminder['tier']}: Please apply for the {reminder['category']} of these civil IDs:</p><ol>{links}</ol>",
        )
        if reminder["mark_field"]:
            names = [record["name"] for record in reminder["records"]]
            frappe.qb.update(PACI).set(PACI[reminder["mark_field"]], 1).where(PACI.name.isin(names)).run()
            for name in names:
                frappe.clear_document_cache("PACI", name)
        sent.append({"category": reminder["category"], "tier": reminder["tier"], "records": len(reminder["records"])})
    except Exception:
        errors.append(f"{title}\\n{frappe.get_traceback()}")

result["apply_reminders_sent"] = sent
result["apply_errors"] = errors
""",
	"Send Hawiyati Reminders To GRD Operator": """# Email each group's missing Hawiyati list to its GRD operator and copy the GRD supervisor, then close the run.
errors = []
sent = []
for reminder in hawiyati_reminders:
    title = f"Reminder: Upload Hawiyati for {reminder['category']} PACI"
    try:
        if not reminder["operator"]:
            frappe.throw(f"No GRD operator is set in HR Settings for {reminder['category']} PACI, so the reminder was not sent.")
        links = "".join(
            "<li><a href='{0}'>{1}</a></li>".format(
                frappe.utils.get_url_to_form("PACI", record["name"]),
                frappe.utils.escape_html(record["civil_id"] or record["name"]),
            )
            for record in reminder["records"]
        )
        frappe.sendmail(
            recipients=[reminder["operator"]],
            cc=[reminder["cc"]] if reminder["cc"] else None,
            subject=title,
            message=f"<p>Please upload the Hawiyati of these {reminder['category']} civil IDs:</p><ol>{links}</ol>",
        )
        sent.append({"category": reminder["category"], "records": len(reminder["records"])})
    except Exception:
        errors.append(f"{title}\\n{frappe.get_traceback()}")

result["hawiyati_reminders_sent"] = sent
result["run_errors"] = apply_errors + errors
result["run_success"] = not result["run_errors"]
result["run_title"] = "Civil ID Reminders"
""",
}


def run(script_name, doc, **task_data):
	"""Run a script the way the Processa engine does and return its result."""
	result = {}
	namespace = {
		"frappe": frappe,
		"doc": doc,
		"task_data": task_data,
		"result": result,
		"context_doctype": "PACI",
		"context_docname": doc.name,
	}
	with patch("frappe.msgprint"):
		exec(SCRIPTS[script_name], namespace)
	return result


class TestSiteScripts(FrappeTestCase):
	def test_site_scripts_match_this_file(self):
		for name, body in SCRIPTS.items():
			saved = frappe.db.get_value("Server Script", name, "script")
			if saved is None:
				continue
			self.assertEqual(saved.strip(), body.strip(), name)


def a_paci(**kw):
	doc = frappe.new_doc("PACI")
	doc.name = kw.pop("name", "PACI-PROCESSA-TEST-1")
	doc.update(kw)
	return doc


def an_employee(**filters):
	return frappe.get_all(
		"Employee",
		filters={"status": "Active", "relieving_date": ["is", "not set"], **filters},
		pluck="name", limit=1, order_by="creation desc",
	)[0]


class TestValidatePACIStep(FrappeTestCase):
	def valid(self, doc, action):
		return run("Validate PACI Step", doc, action=action)["step_valid"]

	def test_save_is_for_a_renewal_or_transfer(self):
		self.assertTrue(self.valid(a_paci(workflow_state="Draft", category="Renewal"), "Save"))
		self.assertFalse(self.valid(a_paci(workflow_state="Draft", category="New Application"), "Save"))
		self.assertTrue(self.valid(a_paci(workflow_state="Draft", category="New Application"), "Cancel"))

	def test_done_needs_the_invoice_unless_no_payment_is_due(self):
		doc = a_paci(workflow_state="Pending by GR Operator", new_civil_id_expiry_date=today())
		self.assertFalse(self.valid(doc, "Done"))
		doc.upload_civil_id_payment = "/files/i.pdf"
		self.assertTrue(self.valid(doc, "Done"))
		doc.upload_civil_id_payment, doc.no_payment_required = None, 1
		self.assertTrue(self.valid(doc, "Done"))

	def test_no_payment_required_needs_the_tick_and_the_expiry(self):
		doc = a_paci(workflow_state="Pending by GR Operator", new_civil_id_expiry_date=today())
		self.assertFalse(self.valid(doc, "No Payment Required"))
		doc.no_payment_required = 1
		self.assertTrue(self.valid(doc, "No Payment Required"))
		doc.new_civil_id_expiry_date = None
		self.assertFalse(self.valid(doc, "No Payment Required"))

	def test_the_update_actions_follow_the_pro_user(self):
		doc = a_paci(workflow_state="Pending by GR Operator")
		self.assertTrue(self.valid(doc, "Update Address"))
		self.assertFalse(self.valid(doc, "Update Address By PRO"))
		doc.pro_user = "Administrator"
		self.assertFalse(self.valid(doc, "Update Photo"))
		self.assertTrue(self.valid(doc, "Update Photo by PRO"))

	def test_the_pro_files_with_a_reference(self):
		doc = a_paci(workflow_state="Pending by PRO", pro_user="Administrator")
		self.assertFalse(self.valid(doc, "Submit"))
		doc.paci_reference_number = "REF-1"
		self.assertTrue(self.valid(doc, "Submit"))

	def test_a_rejection_needs_its_reason(self):
		doc = a_paci(workflow_state="Pending by PACI")
		self.assertFalse(self.valid(doc, "Reject"))
		doc.paci_rejection_reason = "x"
		self.assertTrue(self.valid(doc, "Reject"))


class TestCompletePACI(FrappeTestCase):
	def setUp(self):
		self.employee = an_employee()

	def test_records_the_civil_id_and_opens_one_bank_account(self):
		frappe.db.delete("Bank Account", {"party_type": "Employee", "party": self.employee})
		doc = a_paci(employee=self.employee, new_civil_id_expiry_date="2028-03-31", upload_civil_id="/files/c.pdf")
		result = run("Complete PACI", doc)
		self.assertEqual(str(frappe.db.get_value("Employee", self.employee, "civil_id_expiry_date")), "2028-03-31")
		self.assertTrue(frappe.db.exists("Employee Document", {"parent": self.employee, "document_name": "Civil ID"}))
		self.assertTrue(frappe.db.exists("Bank Account", result["bank_account"]))
		self.assertNotIn("bank_account", run("Complete PACI", doc))

	def test_a_damj_writes_the_original_civil_id(self):
		run("Complete PACI", a_paci(employee=self.employee, new_civil_id_expiry_date=today(), damj_is_applicable=1, original_civil_id="288888888888"))
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "one_fm_civil_id"), "288888888888")


OPERATOR, TRANSFER_OPERATOR, SUPERVISOR = "grd.op@example.com", "grd.transfer@example.com", "grd.sup@example.com"


def run_reminder(script_name, **task_data):
	"""Run a timer script: no document, and the task data are plain names."""
	result = {}
	exec(SCRIPTS[script_name], {"frappe": frappe, "task_data": task_data, "result": result, **task_data})
	return result


class ReminderTestCase(FrappeTestCase):
	def setUp(self):
		self.prefix = frappe.generate_hash(length=10)
		for field, value in (
			("default_grd_operator", OPERATOR),
			("default_grd_operator_transfer", TRANSFER_OPERATOR),
			("default_grd_supervisor", SUPERVISOR),
		):
			frappe.db.set_single_value("HR Settings", field, value)
		frappe.db.set_single_value("ONEFM General Setting", "enable_scheduler_event_emails", 1)
		# Only the records of the test are due.
		frappe.db.set_value("PACI", {"workflow_state": ["in", ("Pending by GR Operator",)]}, "workflow_state", "Completed", update_modified=False)

	def record(self, suffix, **values):
		name = f"{self.prefix}-{suffix}"
		frappe.get_doc({"doctype": "PACI", "name": name, "civil_id": "2" + suffix.zfill(11), "docstatus": 0, "category": "Renewal", "workflow_state": "Pending by GR Operator", "date_of_application": today(), **values}).db_insert()
		return name

	def flags(self, name):
		return tuple(frappe.db.get_value("PACI", name, ["reminder_grd_operator", "reminder_grd_operator_again"]))


class TestCivilIDReminderScripts(ReminderTestCase):
	def apply_reminders(self):
		return run_reminder("Find PACI Records Due For Apply Reminder")["apply_reminders"]

	def send_apply(self, reminders):
		return run_reminder("Send Apply Reminders To GRD Operator", apply_reminders=reminders)

	def send_hawiyati(self, reminders, apply_errors=()):
		return run_reminder("Send Hawiyati Reminders To GRD Operator", hawiyati_reminders=reminders, apply_errors=list(apply_errors))

	def test_only_unpaid_waiting_records_that_are_due_get_the_apply_reminder(self):
		renewal, transfer = self.record("1"), self.record("2", category="Transfer")
		self.record("3", category="New Application")
		self.record("4", workflow_state="Draft")
		self.record("5", payment_date=now_datetime())
		self.record("6", date_of_application=add_days(today(), 1))
		listed = {r["category"]: (r["operator"], [row["name"] for row in r["records"]]) for r in self.apply_reminders()}
		self.assertEqual(listed, {"Renewal": (OPERATOR, [renewal]), "Transfer": (TRANSFER_OPERATOR, [transfer])})

	def test_the_highest_apply_reminder_goes_first(self):
		self.assertEqual(self.apply_reminders(), [])
		self.record("1")
		self.assertEqual([r["tier"] for r in self.apply_reminders()], ["First Reminder"])
		self.record("2", reminder_grd_operator=1)
		self.assertEqual([r["tier"] for r in self.apply_reminders()], ["Second Reminder"])
		third = self.record("3", reminder_grd_operator=1, reminder_grd_operator_again=1)
		reminders = self.apply_reminders()
		self.assertEqual([(r["tier"], [row["name"] for row in r["records"]]) for r in reminders], [("Third Reminder", [third])])

	def test_nothing_is_listed_while_scheduler_emails_are_off(self):
		self.record("1")
		frappe.db.set_single_value("ONEFM General Setting", "enable_scheduler_event_emails", 0)
		result = run_reminder("Find PACI Records Due For Apply Reminder")
		self.assertFalse(result["emails_enabled"])
		self.assertEqual(result["apply_reminders"], [])

	def test_hawiyati_is_asked_for_two_days_after_payment(self):
		late = self.record("1", payment_date=f"{add_days(today(), -2)} 18:00:00")
		self.record("2", payment_date=f"{add_days(today(), -1)} 00:00:00")
		self.record("3")
		self.record("4", payment_date=f"{add_days(today(), -9)} 10:00:00", upload_hawiyati="/files/h.pdf")
		reminders = run_reminder("Find PACI Records Missing Hawiyati", emails_enabled=True)["hawiyati_reminders"]
		self.assertEqual([(r["category"], r["cc"], [row["name"] for row in r["records"]]) for r in reminders], [("Renewal", SUPERVISOR, [late])])

	def test_sent_apply_reminders_move_each_record_one_step(self):
		name = self.record("1")
		for cc, flags in ((None, (1, 0)), (None, (1, 1)), ([SUPERVISOR], (1, 1))):
			with patch("frappe.sendmail") as sendmail:
				self.assertEqual(self.send_apply(self.apply_reminders())["apply_errors"], [])
			self.assertEqual(sendmail.call_args.kwargs["recipients"], [OPERATOR])
			self.assertEqual(sendmail.call_args.kwargs["cc"], cc)
			self.assertEqual(self.flags(name), flags)

	def test_a_failed_apply_reminder_marks_nothing_and_fails_the_run(self):
		renewal, transfer = self.record("1"), self.record("2", category="Transfer")
		frappe.db.set_single_value("HR Settings", "default_grd_operator", "")
		with patch("frappe.sendmail"):
			errors = self.send_apply(self.apply_reminders())["apply_errors"]
			result = self.send_hawiyati([], errors)
		self.assertEqual(len(errors), 1)
		self.assertEqual(self.flags(renewal), (0, 0))
		self.assertEqual(self.flags(transfer), (1, 0))
		self.assertEqual(result["run_errors"], errors)
		self.assertFalse(result["run_success"])

	def test_the_hawiyati_reminder_copies_the_supervisor(self):
		reminder = {"category": "Renewal", "operator": OPERATOR, "cc": SUPERVISOR, "records": [{"name": "PACI-1", "civil_id": "<b>1</b>"}]}
		with patch("frappe.sendmail") as sendmail:
			self.assertTrue(self.send_hawiyati([reminder])["run_success"])
		self.assertEqual(sendmail.call_args.kwargs["cc"], [SUPERVISOR])
		self.assertIn("&lt;b&gt;1", sendmail.call_args.kwargs["message"])
		with patch("frappe.sendmail", side_effect=RuntimeError("mail server down")):
			result = self.send_hawiyati([reminder])
		self.assertFalse(result["run_success"])
		self.assertIn("mail server down", result["run_errors"][0])


class TestPaciReminderJobsRemoved(FrappeTestCase):
	REMOVED = (
		"notify_operator_to_take_hawiyati_renewal",
		"notify_operator_to_take_hawiyati_transfer",
		"system_remind_renewal_operator_to_apply",
		"system_remind_transfer_operator_to_apply",
		"notification_reminder",
		"email_notification_reminder",
		"send_email",
	)

	def test_no_paci_reminder_is_scheduled(self):
		from one_fm import hooks

		scheduled = [method for methods in hooks.scheduler_events["cron"].values() for method in methods]
		self.assertFalse([m for m in scheduled if "doctype.paci.paci." in m])

	def test_the_reminder_functions_are_gone(self):
		from one_fm.grd.doctype.paci import paci

		self.assertFalse([name for name in self.REMOVED if hasattr(paci, name)])
