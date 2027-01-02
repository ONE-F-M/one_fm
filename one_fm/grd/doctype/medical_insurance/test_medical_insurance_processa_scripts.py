# Copyright (c) 2026, ONE FM and Contributors
# See license.txt
"""The Server Scripts the Medical Insurance Lifecycle and Medical Insurance Reminders processes run as script tasks.

The scripts live on the site and move between sites with the process export, so their
bodies are mirrored here. test_site_scripts_match_this_file catches a site copy that has
drifted from the reviewed one.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, now_datetime, today

SCRIPTS = {
	"Validate Medical Insurance Completion": """# Checks a Medical Insurance before the process completes it.
# Sets result["completion_valid"]; on False the process reopens the Apply Online task.
errors = []

if not doc.upload_medical_insurance:
	errors.append(frappe._("You need to upload the Medical Insurance document before you can mark this record as Done."))

# A policy opened by a Preparation completes only after its Work Permit.
if doc.preparation and doc.employee and doc.insurance_status in ("Renewal", "New", "Local Transfer"):
	pending = frappe.db.get_value(
		"Work Permit",
		{"preparation": doc.preparation, "employee": doc.employee, "docstatus": ["!=", 2], "workflow_state": ["!=", "Completed"]},
		"name",
	)
	if pending:
		errors.append(frappe._("Work Permit {0} has to be completed first.").format(frappe.bold(pending)))

result["completion_valid"] = not errors
for e in errors:
	frappe.msgprint(e, title=frappe._("Cannot Complete"), indicator="red")
""",
	"Complete Medical Insurance": """# Runs once the Medical Insurance is Completed. Records who completed it, and for a Local
# Transfer opens the transfer Residency.
frappe.db.set_value("Medical Insurance", doc.name, {
	"status": "Submitted",
	# modified_by is the user whose Done action completed the record.
	"medical_insurance_submitted_by": doc.modified_by,
	"medical_insurance_submitted_on": frappe.utils.now_datetime(),
})

if doc.insurance_status == "Local Transfer" and doc.employee:
	residency = frappe.get_doc({
		"doctype": "Residency", "employee": doc.employee, "renewal_or_extend": "Transfer",
		"category": "Transfer", "date_of_application": frappe.utils.today(),
	}).insert()
	result["transfer_residency"] = residency.name
""",
	"Medical Insurance Reminders - Check Emails Enabled": """# Scheduler emails are switched on or off in ONEFM General Setting. Shared by both branches.
result["emails_enabled"] = bool(
    frappe.db.get_single_value("ONEFM General Setting", "enable_scheduler_event_emails")
)
""",
	"Medical Insurance Reminders - Determine Reminder Digest": """# Pick the one reminder this run sends: the highest one that has records. Shared by both branches.
tiers = {"Third": [], "Second": [], "First": []}
for record in records:
    row = {"name": record["name"], "civil_id": record["civil_id"]}
    if record["reminder_grd_operator_again"]:
        tiers["Third"].append(row)
    elif record["reminder_grd_operator"]:
        tiers["Second"].append(row)
    else:
        tiers["First"].append(row)

digest = next((name for name in ("Third", "Second", "First") if tiers[name]), "None")
result["reminder_digest"] = digest
result["digest_records"] = tiers.get(digest, [])
""",
	"Medical Insurance Reminders - Query Due Records": """# List the Medical Insurance records waiting on the GR Operator whose date of application has come.
# Shared by the Renewal/New and Local Transfer branches.
BRANCHES = {
    "task_query_renewal": ("Renewal/New", ("Renewal", "New"), "default_grd_operator"),
    "task_query_transfer": ("Local Transfer", ("Local Transfer",), "default_grd_operator_transfer"),
}
label, insurance_statuses, operator_field = BRANCHES[bpmn_id]

result["branch"] = {
    "label": label,
    "operator": frappe.db.get_single_value("HR Settings", operator_field),
    "supervisor": frappe.db.get_single_value("HR Settings", "default_grd_supervisor"),
}
result["records"] = [
    dict(record)
    for record in frappe.get_all(
        "Medical Insurance",
        filters={
            "date_of_application": ["<=", frappe.utils.today()],
            "workflow_state": "Apply Online by GR Operator",
            "insurance_status": ["in", insurance_statuses],
        },
        fields=["name", "civil_id", "reminder_grd_operator", "reminder_grd_operator_again"],
        order_by="name asc",
    )
]
""",
	"Medical Insurance Reminders - Send Digest": """# Email the GRD operator the records of this branch's reminder. Shared by the six Send steps.
# The third (final) reminder copies the GRD supervisor.
WORDING = {
    "First": ("First Reminder: Medical Insurance {0} Due", "The following Medical Insurance records are due for {1} and require action."),
    "Second": ("Second Reminder: Medical Insurance {0} Due", "The following Medical Insurance records are still due for {1} and require action."),
    "Third": ("Final Reminder: Medical Insurance {0} Due", "The following Medical Insurance records are due for {1} and require urgent action."),
}
subject, intro = [text.format(branch["label"], branch["label"].lower()) for text in WORDING[reminder_digest]]
sent = False
try:
    if not branch["operator"]:
        frappe.throw(f"No GRD operator is set in HR Settings for {branch['label']} Medical Insurance.")
    links = "".join(
        "<li><a href='{0}'>{1}</a></li>".format(
            frappe.utils.get_url_to_form("Medical Insurance", record["name"]),
            frappe.utils.escape_html(record["civil_id"] or record["name"]),
        )
        for record in digest_records
    )
    frappe.sendmail(
        recipients=[branch["operator"]],
        cc=[branch["supervisor"]] if reminder_digest == "Third" and branch["supervisor"] else None,
        subject=subject,
        message=f"<p>{intro}</p><ol>{links}</ol>",
    )
    sent = True
except Exception:
    # The other branch still runs, and these records get the same reminder on the next run.
    frappe.log_error(title=f"Medical Insurance Reminders: {subject} not sent"[:140], message=frappe.get_traceback())

result["reminder_sent"] = sent
""",
	"Medical Insurance Reminders - Set Reminder Flag": """# Mark the records the first or second reminder covered, so the next run sends the next one.
# Shared by the four Set Flag steps.
FLAGS = {"First": "reminder_grd_operator", "Second": "reminder_grd_operator_again"}
if reminder_sent:
    MedicalInsurance = frappe.qb.DocType("Medical Insurance")
    names = [record["name"] for record in digest_records]
    frappe.qb.update(MedicalInsurance).set(MedicalInsurance[FLAGS[reminder_digest]], 1).where(MedicalInsurance.name.isin(names)).run()
    for name in names:
        frappe.clear_document_cache("Medical Insurance", name)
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
		"context_doctype": "Medical Insurance",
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


class TestValidateMedicalInsuranceCompletion(FrappeTestCase):
	def policy(self, **kw):
		doc = frappe.new_doc("Medical Insurance")
		doc.name = "MI-PROCESSA-TEST-1"
		doc.update(kw)
		return doc

	def test_the_policy_upload_is_required(self):
		doc = self.policy(insurance_status="Renewal")
		self.assertFalse(run("Validate Medical Insurance Completion", doc)["completion_valid"])
		doc.upload_medical_insurance = "/files/policy.pdf"
		self.assertTrue(run("Validate Medical Insurance Completion", doc)["completion_valid"])

	def test_a_preparation_policy_waits_for_its_work_permit(self):
		pending = frappe.db.get_value("Work Permit", {"docstatus": 0, "preparation": ["is", "set"], "workflow_state": ["!=", "Completed"]}, ["preparation", "employee"], as_dict=True)
		if not pending:
			self.skipTest("No open Work Permit opened by a Preparation on this site")
		doc = self.policy(insurance_status="Renewal", upload_medical_insurance="/files/p.pdf", preparation=pending.preparation, employee=pending.employee)
		self.assertFalse(run("Validate Medical Insurance Completion", doc)["completion_valid"])
		doc.insurance_status = "Cancellation"
		self.assertTrue(run("Validate Medical Insurance Completion", doc)["completion_valid"])


class TestCompleteMedicalInsurance(FrappeTestCase):
	def test_records_who_completed_it(self):
		name = frappe.db.get_value("Medical Insurance", {"docstatus": 0, "insurance_status": ["!=", "Local Transfer"]}, "name")
		doc = frappe.get_doc("Medical Insurance", name)
		doc.modified_by = "Administrator"
		run("Complete Medical Insurance", doc)
		values = frappe.db.get_value("Medical Insurance", name, ["status", "medical_insurance_submitted_by", "medical_insurance_submitted_on"], as_dict=True)
		self.assertEqual(values.status, "Submitted")
		self.assertEqual(values.medical_insurance_submitted_by, "Administrator")
		self.assertTrue(values.medical_insurance_submitted_on)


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
		frappe.db.set_value("Medical Insurance", {"workflow_state": ["in", ("Apply Online by GR Operator",)]}, "workflow_state", "Completed", update_modified=False)

	def record(self, suffix, **values):
		name = f"{self.prefix}-{suffix}"
		frappe.get_doc({"doctype": "Medical Insurance", "name": name, "civil_id": "2" + suffix.zfill(11), "docstatus": 0, "insurance_status": "Renewal", "workflow_state": "Apply Online by GR Operator", "date_of_application": today(), **values}).db_insert()
		return name

	def flags(self, name):
		return tuple(frappe.db.get_value("Medical Insurance", name, ["reminder_grd_operator", "reminder_grd_operator_again"]))


class TestMedicalInsuranceReminderScripts(ReminderTestCase):
	def query(self, bpmn_id="task_query_renewal"):
		return run_reminder("Medical Insurance Reminders - Query Due Records", bpmn_id=bpmn_id)

	def send(self, digest, **branch):
		return run_reminder(
			"Medical Insurance Reminders - Send Digest",
			reminder_digest=digest,
			branch={"label": "Renewal/New", "operator": OPERATOR, "supervisor": SUPERVISOR, **branch},
			digest_records=[{"name": "MI-1", "civil_id": "<b>1</b>"}],
		)["reminder_sent"]

	def test_the_email_switch_is_read(self):
		script = "Medical Insurance Reminders - Check Emails Enabled"
		self.assertTrue(run_reminder(script)["emails_enabled"])
		frappe.db.set_single_value("ONEFM General Setting", "enable_scheduler_event_emails", 0)
		self.assertFalse(run_reminder(script)["emails_enabled"])

	def test_only_waiting_records_that_are_due_are_listed(self):
		due = [self.record("1"), self.record("2", insurance_status="New")]
		self.record("3", date_of_application=add_days(today(), 1))
		self.record("4", workflow_state="Draft")
		self.record("5", insurance_status="Cancellation")
		transfer = self.record("6", insurance_status="Local Transfer")
		result = self.query()
		self.assertEqual([r["name"] for r in result["records"]], due)
		self.assertEqual(result["branch"]["operator"], OPERATOR)
		result = self.query("task_query_transfer")
		self.assertEqual([r["name"] for r in result["records"]], [transfer])
		self.assertEqual(result["branch"]["operator"], TRANSFER_OPERATOR)

	def test_the_highest_reminder_goes_first(self):
		def determine(*flags):
			records = [{"name": f"MI-{i}", "civil_id": str(i), "reminder_grd_operator": a, "reminder_grd_operator_again": b} for i, (a, b) in enumerate(flags)]
			result = run_reminder("Medical Insurance Reminders - Determine Reminder Digest", records=records)
			return result["reminder_digest"], [r["name"] for r in result["digest_records"]]

		self.assertEqual(determine(), ("None", []))
		self.assertEqual(determine((0, 0)), ("First", ["MI-0"]))
		self.assertEqual(determine((0, 0), (1, 0)), ("Second", ["MI-1"]))
		self.assertEqual(determine((0, 0), (1, 0), (1, 1)), ("Third", ["MI-2"]))

	def test_only_the_third_reminder_copies_the_supervisor(self):
		for digest, cc in (("First", None), ("Second", None), ("Third", [SUPERVISOR])):
			with patch("frappe.sendmail") as sendmail:
				self.assertTrue(self.send(digest))
			self.assertEqual(sendmail.call_args.kwargs["recipients"], [OPERATOR])
			self.assertEqual(sendmail.call_args.kwargs["cc"], cc)
			self.assertIn("&lt;b&gt;1", sendmail.call_args.kwargs["message"])

	def test_an_email_that_cannot_go_out_is_logged(self):
		with patch("frappe.sendmail") as sendmail, patch("frappe.log_error") as log_error:
			self.assertFalse(self.send("First", operator=None))
		sendmail.assert_not_called()
		log_error.assert_called_once()

	def test_only_listed_records_of_a_sent_reminder_are_marked(self):
		listed, other = self.record("1"), self.record("2")

		def mark(digest, sent):
			run_reminder("Medical Insurance Reminders - Set Reminder Flag", reminder_digest=digest, digest_records=[{"name": listed}], reminder_sent=sent)

		mark("First", False)
		self.assertEqual(self.flags(listed), (0, 0))
		mark("First", True)
		self.assertEqual(self.flags(listed), (1, 0))
		mark("Second", True)
		self.assertEqual(self.flags(listed), (1, 1))
		self.assertEqual(self.flags(other), (0, 0))


class TestMedicalInsuranceReminderJobsRemoved(FrappeTestCase):
	REMOVED = (
		"system_remind_renewal_operator_to_apply_mi",
		"system_remind_transfer_operator_to_apply_mi",
		"notification_reminder",
		"email_notification_reminder",
		"send_email",
		"create_notification_log",
	)

	def test_no_medical_insurance_reminder_is_scheduled(self):
		from one_fm import hooks

		scheduled = [method for methods in hooks.scheduler_events["cron"].values() for method in methods]
		self.assertFalse([m for m in scheduled if "medical_insurance.medical_insurance.system_remind" in m])

	def test_the_reminder_functions_are_gone(self):
		from one_fm.grd.doctype.medical_insurance import medical_insurance

		self.assertFalse([name for name in self.REMOVED if hasattr(medical_insurance, name)])
