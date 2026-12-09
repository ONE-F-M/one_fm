# Copyright (c) 2026, ONE FM and Contributors
# See license.txt

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.one_fm.doctype.candidate_country_process.test_candidate_country_process_processa_rules import (
	patch_ccp_rules,
)


def setUpModule():
	global CCP_RULES
	CCP_RULES = patch_ccp_rules()
	CCP_RULES.start()


def tearDownModule():
	CCP_RULES.stop()


class TestArrivalandDeployment(FrappeTestCase):
	def test_arrival_date_mandatory_for_onboarding(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.candidate_name = "Test Candidate"
		doc.onboarding_officer = "Administrator"
		doc.general_services = "Administrator"
		doc.warehouse = "Administrator"
		doc.workflow_state = "Pending Onboarding"
		
		# Should throw exception because arrival_date is missing
		self.assertRaises(frappe.ValidationError, doc.validate)
		
		# Once arrival_date is set, it should pass (for local hire since no CCP)
		doc.arrival_date = frappe.utils.today()
		doc.validate() # Should not raise exception
		
	def test_overseas_flight_details_mandatory(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.candidate_name = "Overseas Candidate"
		doc.candidate_country_process = "CCP-TEST-001"
		doc.onboarding_officer = "Administrator"
		doc.transportation_manager = "Administrator"
		doc.finance = "Administrator"
		doc.general_services = "Administrator"
		doc.warehouse = "Administrator"
		doc.workflow_state = "Pending Onboarding"
		doc.arrival_date = frappe.utils.today()
		
		# Should throw exception because flight details are missing for overseas
		self.assertRaises(frappe.ValidationError, doc.validate)

	def test_overseas_hire_needs_only_the_ticket(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.candidate_name = "Overseas Ticket Only"
		doc.candidate_country_process = "CCP-TEST-001"
		doc.workflow_state = "Pending Onboarding"
		doc.arrival_date = frappe.utils.today()
		doc.ticket_attachment = "/private/files/test-ticket.pdf"

		doc.validate()


class TestOnboardingOfficerEmail(FrappeTestCase):
	def test_subject_has_the_arrival_date_and_hr_mailbox_is_copied(self):
		hiring_settings = frappe.get_single("Hiring Settings")
		hiring_settings.set(
			"arrival_department_emails",
			[
				{"department": "Onboarding", "email": "test_hr_mailbox@example.com"},
			],
		)
		hiring_settings.save()
		doc = frappe.new_doc("Arrival and Deployment")
		doc.candidate_name = "Test Onboarding Email"
		doc.onboarding_officer = "Administrator"
		doc.arrival_date = "2026-10-15"

		with patch("frappe.enqueue") as enqueue:
			doc.notify_onboarding_officer()

		email = enqueue.call_args.kwargs
		self.assertIn(frappe.utils.formatdate("2026-10-15"), email["subject"])
		self.assertIn("<b>Arrival Date:</b> 15th October 2026", email["message"])
		self.assertIn("<th", email["message"])
		self.assertIn("Test Onboarding Email", email["message"])
		self.assertIn("Dear Onboarding Team,", email["message"])
		self.assertEqual(email["cc"], "test_hr_mailbox@example.com")

		from frappe.email.doctype.email_account.email_account import EmailAccount

		account = EmailAccount.find_default_outgoing()
		self.assertEqual(email["sender"], f"Administrator <{account.email_id}>")
		self.assertEqual(email["reply_to"], frappe.db.get_value("User", "Administrator", "email"))
		self.assertIn("Arrival ticket was assigned by Administrator.", email["message"])
		self.assertNotIn("Best Regards", email["message"])

		doc.email_onboarding_mailbox = 0
		with patch("frappe.enqueue") as enqueue:
			doc.notify_onboarding_officer()
		self.assertIsNone(enqueue.call_args.kwargs["cc"])

	def test_second_onboarding_officer_gets_the_email_and_the_task(self):
		second = "test_second_onboarding@example.com"
		if not frappe.db.exists("User", second):
			frappe.get_doc(
				{"doctype": "User", "email": second, "first_name": "Second", "send_welcome_email": 0}
			).insert()
		doc = frappe.get_doc(
			{
				"doctype": "Arrival and Deployment",
				"candidate_name": "Test Second Officer",
				"arrival_date": "2026-10-15",
				"onboarding_officer": "Administrator",
				"second_onboarding_officer": second,
			}
		).insert()

		with patch("frappe.enqueue") as enqueue:
			doc.notify_onboarding_officer()

		self.assertIn(second, enqueue.call_args.kwargs["recipients"])
		self.assertTrue(
			frappe.db.exists("ToDo", {"reference_name": doc.name, "allocated_to": second, "status": "Open"})
		)


class TestPendingOnboardingEditors(FrappeTestCase):
	def test_onboarding_officer_and_recruiter_can_edit_pending_onboarding(self):
		from one_fm.patches.v15_0 import (
			allow_onboarding_officer_to_edit_pending_onboarding_arrivals as patch_module,
		)

		if not frappe.db.exists("Workflow", "Arrival and Deployment"):
			self.skipTest("Arrival and Deployment workflow is created by earlier patches")
		workflow = frappe.get_doc("Workflow", "Arrival and Deployment")
		workflow.states = [
			d
			for d in workflow.states
			if not (d.state == "Pending Onboarding" and d.allow_edit == "Onboarding Officer")
		]
		recruiter_row = next(d for d in workflow.states if d.state == "Pending Onboarding")
		recruiter_row.message = "Test Pending Onboarding message"
		workflow.save()

		patch_module.execute()
		patch_module.execute()

		workflow = frappe.get_doc("Workflow", "Arrival and Deployment")
		rows = {d.allow_edit: d for d in workflow.states if d.state == "Pending Onboarding"}
		self.assertCountEqual(rows, ["Recruiter", "Onboarding Officer"])
		self.assertEqual(rows["Onboarding Officer"].message, "Test Pending Onboarding message")
		self.assertEqual(rows["Onboarding Officer"].doc_status, rows["Recruiter"].doc_status)


TRANSPORTATION_USER = "test_ad_transport@example.com"
SECOND_TRANSPORTATION_USER = "test_ad_transport_2@example.com"


class TestArrivalEndsWithTransportation(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from one_fm.patches.v15_0 import end_arrival_at_transportation_confirmation

		if not frappe.db.exists("Workflow", "Arrival and Deployment"):
			raise unittest.SkipTest("Arrival and Deployment workflow is created by earlier patches")
		end_arrival_at_transportation_confirmation.execute()
		for user in (TRANSPORTATION_USER, SECOND_TRANSPORTATION_USER):
			if not frappe.db.exists("User", user):
				frappe.get_doc(
					{"doctype": "User", "email": user, "first_name": "Transport", "send_welcome_email": 0}
				).insert()

	def test_workflow_offers_confirm_onboarding_then_arrival_by_hire_type(self):
		workflow = frappe.get_doc("Workflow", "Arrival and Deployment")
		transitions = {(t.state, t.action, t.allowed): t.condition or "" for t in workflow.transitions}

		self.assertIn(("Pending Onboarding", "Confirm Onboarding", "Onboarding Officer"), transitions)
		self.assertIn(("Pending Onboarding", "Confirm Onboarding", "Recruiter"), transitions)
		self.assertIn(("Pick Up Arranged", "Arrived", "Recruiter"), transitions)
		self.assertEqual(transitions[("Onboarding Confirmed", "Arrived", "Recruiter")], "")
		self.assertNotIn(("Onboarding Confirmed", "Arrange Pick Up", "Recruiter"), transitions)
		self.assertNotIn(("Onboarding Confirmed", "Did Not Arrive", "Transportation Manager"), transitions)
		self.assertNotIn(("Onboarding Confirmed", "Arrived", "Transportation Manager"), transitions)
		self.assertEqual(
			transitions[("Onboarding Confirmed", "Arrange Pick Up", "Transportation Manager")],
			"doc.candidate_country_process",
		)
		self.assertIn(("Pick Up Arranged", "Arrived", "Transportation Manager"), transitions)
		self.assertIn(("Pick Up Arranged", "Did Not Arrive", "Transportation Manager"), transitions)
		self.assertEqual(
			transitions[("Onboarding Confirmed", "Did Not Arrive", "Onboarding Officer")],
			"not doc.candidate_country_process",
		)
		editors = {(d.state, d.allow_edit) for d in workflow.states}
		self.assertIn(("Onboarding Confirmed", "Transportation Manager"), editors)
		self.assertFalse([t for t in workflow.transitions if t.action == "Submit to Support Departments"])
		self.assertFalse(frappe.db.exists("DocType", "Arrival Acknowledgement"))

	def test_local_hire_keeps_the_onboarding_task_until_marked(self):
		ard = _make_arrival("Test Local Keeps Task")
		for state in ("Pending Onboarding", "Onboarding Confirmed"):
			ard.workflow_state = state
			ard.save()

		self.assertEqual(_open_assignees(ard), {"Administrator"})
		self.assertEqual(ard.status, "Arriving")

		ard.workflow_state = "Arrived"
		ard.save()
		self.assertEqual(_open_assignees(ard), set())
		self.assertEqual(ard.status, "Joined")
		self.assertTrue(
			frappe.db.exists(
				"ToDo",
				{"reference_name": ard.name, "allocated_to": "Administrator", "status": "Closed"},
			)
		)

	def test_changing_the_transportation_manager_moves_the_pickup_task(self):
		ard = _make_arrival("Test Move Pickup Task")
		for state in ("Pending Onboarding", "Onboarding Confirmed"):
			ard.workflow_state = state
			ard.save()

		ard.transportation_manager = TRANSPORTATION_USER
		ard.save()
		self.assertIn(TRANSPORTATION_USER, _open_assignees(ard))

		ard.transportation_manager = SECOND_TRANSPORTATION_USER
		ard.save()
		self.assertIn(SECOND_TRANSPORTATION_USER, _open_assignees(ard))
		self.assertNotIn(TRANSPORTATION_USER, _open_assignees(ard))

	def test_onboarding_officer_moves_the_pickup_task_after_pick_up_is_arranged(self):
		workflow = frappe.get_doc("Workflow", "Arrival and Deployment")
		self.assertIn(
			("Pick Up Arranged", "Onboarding Officer"), {(d.state, d.allow_edit) for d in workflow.states}
		)

		ard = _make_arrival("Test Reassign Arranged Pickup", transportation_manager=TRANSPORTATION_USER)
		frappe.db.set_value("Arrival and Deployment", ard.name, "workflow_state", "Pick Up Arranged")
		ard.reload()
		ard.assign_transportation_manager()

		ard.transportation_manager = SECOND_TRANSPORTATION_USER
		with patch("frappe.get_roles", return_value=["Onboarding Officer"]):
			ard.save()

		self.assertIn(SECOND_TRANSPORTATION_USER, _open_assignees(ard))
		self.assertNotIn(TRANSPORTATION_USER, _open_assignees(ard))

	def test_recruiter_marking_an_overseas_arrival_cancels_the_pickup_task(self):
		for outcome in ("Arrived", "Did Not Arrive"):
			ard = _make_arrival(f"Test Recruiter Marks {outcome}", transportation_manager=TRANSPORTATION_USER)
			frappe.db.set_value(
				"Arrival and Deployment",
				ard.name,
				{"workflow_state": "Onboarding Confirmed", "candidate_country_process": "CCP-TEST"},
			)
			ard.reload()
			ard.assign_transportation_manager()

			ard.workflow_state = outcome
			ard.flags.ignore_links = True
			with patch("frappe.get_roles", return_value=["Recruiter"]), patch(
				"one_fm.one_fm.doctype.candidate_country_process.candidate_country_process.recalculate_ccp_live_eta"
			):
				ard.save()

			pickup_status = frappe.db.get_value(
				"ToDo",
				{"reference_name": ard.name, "allocated_to": TRANSPORTATION_USER},
				"status",
			)
			self.assertEqual(pickup_status, "Cancelled")

	def test_waiting_pending_support_department_pickups_get_a_task(self):
		from one_fm.patches.v15_0.end_arrival_at_transportation_confirmation import (
			assign_pickups_waiting_in_pending_support_departments,
		)

		ard = _make_arrival("Test Waiting Pickup")
		frappe.db.set_value(
			"Arrival and Deployment",
			ard.name,
			{
				"workflow_state": "Pending Support Departments",
				"candidate_country_process": "CCP-TEST",
				"transportation_manager": TRANSPORTATION_USER,
			},
		)

		assign_pickups_waiting_in_pending_support_departments()

		self.assertIn(TRANSPORTATION_USER, _open_assignees(ard))

	def test_mandatory_fields_stay_mandatory_after_draft(self):
		meta = frappe.get_meta("Arrival and Deployment")
		for fieldname in ("onboarding_officer", "arrival_date"):
			self.assertEqual(
				meta.get_field(fieldname).mandatory_depends_on,
				'eval:doc.workflow_state && doc.workflow_state != "Draft"',
			)

	def test_pick_up_is_arranged_by_the_transportation_manager(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.candidate_country_process = "CCP-TEST"
		doc.workflow_state = "Pick Up Arranged"

		with patch("frappe.get_roles", return_value=["Onboarding Officer"]):
			self.assertRaises(frappe.ValidationError, doc.validate_workflow_role)
		with patch("frappe.get_roles", return_value=["Transportation Manager"]):
			doc.validate_workflow_role()

	def test_overseas_arrival_needs_the_transportation_manager_role(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.candidate_country_process = "CCP-TEST"
		doc.workflow_state = "Arrived"

		with patch("frappe.get_roles", return_value=["Onboarding Officer"]):
			self.assertRaises(frappe.ValidationError, doc.validate_workflow_role)
		with patch("frappe.get_roles", return_value=["Transportation Manager"]):
			doc.validate_workflow_role()

	def test_recruiter_confirms_onboarding_and_marks_arrival(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.candidate_country_process = "CCP-TEST"

		with patch("frappe.get_roles", return_value=["Recruiter"]):
			for state in ("Onboarding Confirmed", "Arrived", "Did Not Arrive"):
				doc.workflow_state = state
				doc.validate_workflow_role()
			doc.workflow_state = "Pick Up Arranged"
			self.assertRaises(frappe.ValidationError, doc.validate_workflow_role)

	def test_local_arrival_is_marked_by_the_onboarding_officer(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.workflow_state = "Did Not Arrive"

		with patch("frappe.get_roles", return_value=["Transportation Manager"]):
			self.assertRaises(frappe.ValidationError, doc.validate_workflow_role)
		with patch("frappe.get_roles", return_value=["Onboarding Officer"]):
			doc.validate_workflow_role()

	def test_overseas_onboarding_needs_a_transportation_manager(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.candidate_country_process = "CCP-TEST"
		doc.arrival_date = "2026-10-20"
		doc.workflow_state = "Onboarding Confirmed"

		with self.assertRaises(frappe.ValidationError) as context:
			doc.validate()
		self.assertIn("Transportation Manager", str(context.exception))


def _open_assignees(doc):
	return set(
		frappe.get_all(
			"ToDo",
			filters={"reference_type": doc.doctype, "reference_name": doc.name, "status": "Open"},
			pluck="allocated_to",
		)
	)


class TestCandidateDetails(FrappeTestCase):
	def test_candidate_detail_fields_fetch_from_existing_fields(self):
		meta = frappe.get_meta("Arrival and Deployment")
		for fieldname in (
			"job_applicant",
			"department",
			"agency",
			"agency_name",
			"gender",
			"nationality",
			"date_of_birth",
		):
			link_field, source = meta.get_field(fieldname).fetch_from.split(".")
			linked_doctype = meta.get_field(link_field).options
			self.assertTrue(
				frappe.get_meta(linked_doctype).has_field(source),
				f"{fieldname} fetches {linked_doctype}.{source}, which does not exist",
			)

	def test_designation_falls_back_to_one_fm_designation(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			get_job_applicant_designation,
		)

		with patch.object(
			frappe.db,
			"get_value",
			return_value=frappe._dict(designation=None, one_fm_designation="Security Guard"),
		):
			self.assertEqual(get_job_applicant_designation("HR-APP-TEST"), "Security Guard")
		with patch.object(
			frappe.db,
			"get_value",
			return_value=frappe._dict(designation="Janitor", one_fm_designation="Security Guard"),
		):
			self.assertEqual(get_job_applicant_designation("HR-APP-TEST"), "Janitor")
		self.assertIsNone(get_job_applicant_designation(None))

	def test_department_comes_from_the_candidate_country_process(self):
		self.assertEqual(
			frappe.get_meta("Arrival and Deployment").get_field("department").fetch_from,
			"candidate_country_process.department",
		)

	def test_hiring_type_follows_the_candidate_country_process(self):
		local = _make_arrival("Test Local Hiring Type")
		self.assertEqual(local.hiring_type, "Local")

		local.candidate_country_process = _make_ccp("Test Overseas Hiring Type").name
		local.save()
		self.assertEqual(local.hiring_type, "Overseas")

	def test_backfill_sets_hiring_type_department_and_agency(self):
		from one_fm.patches.v15_0 import set_hiring_type_and_agency_on_arrivals

		ccp = _make_ccp("Test Backfill CCP")
		agency = frappe.db.get_value(
			"Agency", frappe.db.get_value("Agency Country Process", ccp.agency_country_process, "agency"), ["name", "agency"], as_dict=True
		)
		frappe.db.set_value(
			"Candidate Country Process",
			ccp.name,
			{"agency": agency.name, "agency_name": agency.agency, "department": "_Test Backfill Department"},
		)
		local = _make_arrival("Test Backfill Local")
		overseas = _make_arrival("Test Backfill Overseas")
		frappe.db.set_value("Arrival and Deployment", overseas.name, "candidate_country_process", ccp.name)
		frappe.db.set_value(
			"Arrival and Deployment", {"name": ["in", [local.name, overseas.name]]}, "hiring_type", None, update_modified=False
		)

		set_hiring_type_and_agency_on_arrivals.execute()

		self.assertEqual(frappe.db.get_value("Arrival and Deployment", local.name, "hiring_type"), "Local")
		row = frappe.db.get_value(
			"Arrival and Deployment",
			overseas.name,
			["hiring_type", "department", "agency", "agency_name"],
			as_dict=True,
		)
		self.assertEqual(row.hiring_type, "Overseas")
		self.assertEqual(row.department, "_Test Backfill Department")
		self.assertEqual(row.agency, agency.name)
		self.assertEqual(row.agency_name, agency.agency)

	def test_backfill_skips_a_ccp_whose_job_applicant_no_longer_exists(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			get_job_applicant_designation,
		)
		from one_fm.patches.v15_0 import set_candidate_details_on_arrivals

		ccp = frappe.get_all("Candidate Country Process", pluck="name", limit=1)
		if not ccp:
			raise unittest.SkipTest("No Candidate Country Process to point at a missing Job Applicant")
		frappe.db.set_value("Candidate Country Process", ccp[0], "job_applicant", "HR-APP-DOES-NOT-EXIST")
		ard = frappe.get_doc(
			{
				"doctype": "Arrival and Deployment",
				"candidate_name": "Test Missing Job Applicant",
				"arrival_date": "2026-10-20",
			}
		).insert()
		frappe.db.set_value("Arrival and Deployment", ard.name, "candidate_country_process", ccp[0])

		set_candidate_details_on_arrivals.execute()

		self.assertIsNone(frappe.db.get_value("Arrival and Deployment", ard.name, "job_applicant"))
		self.assertIsNone(get_job_applicant_designation("HR-APP-DOES-NOT-EXIST"))

	def test_backfill_skips_an_arrival_whose_ccp_no_longer_exists(self):
		from one_fm.patches.v15_0 import set_candidate_details_on_arrivals

		ard = frappe.get_doc(
			{
				"doctype": "Arrival and Deployment",
				"candidate_name": "Test Missing CCP",
				"arrival_date": "2026-10-20",
			}
		).insert()
		frappe.db.set_value(
			"Arrival and Deployment", ard.name, "candidate_country_process", "CCP-DOES-NOT-EXIST"
		)

		set_candidate_details_on_arrivals.execute()

		self.assertIsNone(frappe.db.get_value("Arrival and Deployment", ard.name, "job_applicant"))


class TestBulkArrivals(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from one_fm.patches.v15_0 import end_arrival_at_transportation_confirmation

		if not frappe.db.exists("Workflow", "Arrival and Deployment"):
			raise unittest.SkipTest("Arrival and Deployment workflow is created by earlier patches")
		end_arrival_at_transportation_confirmation.execute()
		for user in (TRANSPORTATION_USER, SECOND_TRANSPORTATION_USER):
			if not frappe.db.exists("User", user):
				frappe.get_doc(
					{"doctype": "User", "email": user, "first_name": "Transport", "send_welcome_email": 0}
				).insert()

	def test_bulk_submit_sends_one_email_and_reports_what_could_not_move(self):
		first = _make_arrival("Test Bulk One")
		second = _make_arrival("Test Bulk Two")
		no_date = _make_arrival("Test Bulk No Date")
		frappe.db.set_value("Arrival and Deployment", no_date.name, "arrival_date", None)

		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_submit_to_onboarding,
		)

		with patch("frappe.sendmail") as sendmail, patch("frappe.enqueue") as enqueue:
			bulk_submit_to_onboarding(frappe.as_json([first.name, second.name, no_date.name]))

		self.assertEqual(sendmail.call_count, 1)
		message = sendmail.call_args.kwargs["message"]
		self.assertIn("Arrival ticket was assigned by Administrator.", message)
		self.assertNotIn("Best Regards", message)
		self.assertEqual(
			sendmail.call_args.kwargs["reply_to"], frappe.db.get_value("User", "Administrator", "email")
		)
		self.assertIn("Test Bulk One", message)
		self.assertIn("Arrival and Deployment Documents</a> and prepare accordingly.", message)
		self.assertIn(first.name, message.split("/app/arrival-and-deployment?name=")[1].split('"')[0].replace("%2D", "-"))
		self.assertIn("Test Bulk Two", message)
		self.assertNotIn("Test Bulk No Date", message)
		self.assertFalse([c for c in enqueue.call_args_list if c.kwargs.get("method") is frappe.sendmail])
		self.assertEqual(
			frappe.db.get_value("Arrival and Deployment", first.name, "workflow_state"), "Pending Onboarding"
		)
		self.assertEqual(
			frappe.db.get_value("Arrival and Deployment", no_date.name, "workflow_state"), "Draft"
		)

	def test_bulk_confirm_sends_each_transportation_manager_their_own_email(self):
		arrivals = [
			_make_arrival("Test Pickup One", transportation_manager=TRANSPORTATION_USER),
			_make_arrival("Test Pickup Two", transportation_manager=TRANSPORTATION_USER),
			_make_arrival("Test Pickup Three", transportation_manager=SECOND_TRANSPORTATION_USER),
		]
		for arrival in arrivals:
			arrival.workflow_state = "Pending Onboarding"
			arrival.save()

		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_confirm_onboarding,
		)

		with patch("frappe.sendmail") as sendmail:
			bulk_confirm_onboarding(frappe.as_json([a.name for a in arrivals]))

		recipients = sorted(tuple(c.kwargs["recipients"]) for c in sendmail.call_args_list)
		self.assertEqual(recipients, [(TRANSPORTATION_USER,), (SECOND_TRANSPORTATION_USER,)])

	def test_email_has_one_table_per_arrival_date(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			build_arrivals_tables,
		)

		tables = build_arrivals_tables(
			[
				_make_arrival("Test Flight A1", arrival_date="2026-10-20"),
				_make_arrival("Test Flight A2", arrival_date="2026-10-20"),
				_make_arrival("Test Flight B1", arrival_date="2026-10-22"),
			]
		)
		self.assertEqual(tables.count("<table"), 2)
		self.assertIn("<b>Arrival Date:</b> 20th October 2026", tables)
		self.assertIn("<b>Arrival Date:</b> 22nd October 2026", tables)
		first = frappe.get_value("Arrival and Deployment", {"candidate_name": "Test Flight A1"}, "name")
		self.assertIn(f'<a href="/app/arrival-and-deployment/{first}">{first}</a>', tables)

	def test_arrival_date_reads_as_an_ordinal_date(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			format_arrival_date,
		)

		self.assertEqual(format_arrival_date("2023-05-25"), "25th May 2023")
		self.assertEqual(format_arrival_date("2023-05-01"), "1st May 2023")
		self.assertEqual(format_arrival_date("2023-05-02"), "2nd May 2023")
		self.assertEqual(format_arrival_date("2023-05-03"), "3rd May 2023")
		self.assertEqual(format_arrival_date("2023-05-11"), "11th May 2023")
		self.assertEqual(format_arrival_date("2023-05-22"), "22nd May 2023")
		self.assertEqual(format_arrival_date(None), "TBD")

	def test_one_ticket_is_attached_to_every_selected_arrival_still_open(self):
		ticket = frappe.get_doc(
			{"doctype": "File", "file_name": "test-ticket.txt", "content": b"ticket", "is_private": 1}
		).insert()
		draft = _make_arrival("Test Ticket Draft")
		pending = _make_arrival("Test Ticket Pending")
		pending.workflow_state = "Pending Onboarding"
		pending.save()
		arrived = _make_arrival("Test Ticket Arrived")
		for state in ("Pending Onboarding", "Onboarding Confirmed", "Arrived"):
			arrived.workflow_state = state
			arrived.save()

		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_attach_ticket,
		)

		bulk_attach_ticket(frappe.as_json([draft.name, pending.name, arrived.name]), ticket.file_url)

		for arrival in (draft, pending):
			self.assertEqual(
				frappe.db.get_value("Arrival and Deployment", arrival.name, "ticket_attachment"),
				ticket.file_url,
			)
			self.assertTrue(
				frappe.db.exists("File", {"file_url": ticket.file_url, "attached_to_name": arrival.name})
			)
		self.assertIsNone(frappe.db.get_value("Arrival and Deployment", arrived.name, "ticket_attachment"))


def _make_ccp(candidate_name):
	from one_fm.one_fm.doctype.candidate_country_process.test_candidate_country_process import (
		make_agency_country_process,
	)

	return frappe.get_doc(
		{
			"doctype": "Candidate Country Process",
			"candidate_name": candidate_name,
			"agency_country_process": make_agency_country_process(),
			"start_date": "2026-10-01",
		}
	).insert()


def _make_arrival(candidate_name, arrival_date="2026-10-20", transportation_manager=None):
	return frappe.get_doc(
		{
			"doctype": "Arrival and Deployment",
			"candidate_name": candidate_name,
			"arrival_date": arrival_date,
			"recruiter": "Administrator",
			"onboarding_officer": "Administrator",
			"transportation_manager": transportation_manager,
		}
	).insert()


class TestJobApplicantConnection(FrappeTestCase):
	def test_connections_count_the_linked_job_applicant(self):
		from one_fm.utils import get_sibling_counts

		job_applicant = frappe.get_all("Job Applicant", pluck="name", limit=1)
		if not job_applicant:
			raise unittest.SkipTest("No Job Applicant to link on this site")
		ard = _make_arrival("Test Job Applicant Connection")
		frappe.db.set_value("Arrival and Deployment", ard.name, "job_applicant", job_applicant[0])

		counts = get_sibling_counts("Arrival and Deployment", ard.name, frappe.as_json(["Job Applicant"]))

		self.assertEqual(
			counts["count"]["external_links_found"],
			[{"doctype": "Job Applicant", "count": 1, "open_count": 0}],
		)


SIGNING_RECRUITER = "test_ad_signing_recruiter@example.com"


class TestOnboardingEmailSignedByRecruiter(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from one_fm.patches.v15_0 import end_arrival_at_transportation_confirmation

		if not frappe.db.exists("Workflow", "Arrival and Deployment"):
			raise unittest.SkipTest("Arrival and Deployment workflow is created by earlier patches")
		end_arrival_at_transportation_confirmation.execute()
		if not frappe.db.exists("User", TRANSPORTATION_USER):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": TRANSPORTATION_USER,
					"first_name": "Transport",
					"send_welcome_email": 0,
				}
			).insert()
		if not frappe.db.exists("User", SIGNING_RECRUITER):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": SIGNING_RECRUITER,
					"first_name": "Signing",
					"last_name": "Recruiter",
					"send_welcome_email": 0,
				}
			).insert()

	def test_single_email_names_the_recruiter_who_assigned_the_ticket(self):
		doc = frappe.new_doc("Arrival and Deployment")
		doc.candidate_name = "Test Signed Email"
		doc.onboarding_officer = "Administrator"
		doc.recruiter = SIGNING_RECRUITER
		doc.arrival_date = "2026-10-15"

		with patch("frappe.enqueue") as enqueue:
			doc.notify_onboarding_officer()

		email = enqueue.call_args.kwargs
		self.assertTrue(email["sender"].startswith("Signing Recruiter <"))
		self.assertEqual(email["reply_to"], SIGNING_RECRUITER)
		self.assertIn("Arrival ticket was assigned by Signing Recruiter.", email["message"])

	def test_bulk_submit_makes_the_submitter_the_recruiter_and_signs_one_email(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_submit_to_onboarding,
		)

		mine = _make_arrival("Test Signed Mine")
		theirs = _make_arrival("Test Signed Theirs")
		frappe.db.set_value("Arrival and Deployment", theirs.name, "recruiter", SIGNING_RECRUITER)

		with patch("frappe.sendmail") as sendmail:
			bulk_submit_to_onboarding(frappe.as_json([mine.name, theirs.name]))

		self.assertEqual(
			[c.kwargs["reply_to"] for c in sendmail.call_args_list],
			[frappe.db.get_value("User", "Administrator", "email")],
		)
		self.assertEqual(frappe.db.get_value("Arrival and Deployment", theirs.name, "recruiter"), "Administrator")

	def test_pickup_email_names_the_recruiter_who_assigned_the_ticket(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import (
			bulk_confirm_onboarding,
		)

		arrival = _make_arrival("Test Signed Pickup", transportation_manager=TRANSPORTATION_USER)
		arrival.workflow_state = "Pending Onboarding"
		arrival.save()
		frappe.db.set_value("Arrival and Deployment", arrival.name, "recruiter", SIGNING_RECRUITER)

		with patch("frappe.sendmail") as sendmail:
			bulk_confirm_onboarding(frappe.as_json([arrival.name]))

		self.assertEqual(sendmail.call_args.kwargs["reply_to"], SIGNING_RECRUITER)
		self.assertIn("Arrival ticket was assigned by Signing Recruiter.", sendmail.call_args.kwargs["message"])


class TestArrivalUpdatesCandidateCountryProcess(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from one_fm.one_fm.doctype.candidate_country_process.test_candidate_country_process import (
			make_agency_country_process,
		)

		cls.agency_country_process = make_agency_country_process()
		if not frappe.db.exists("User", SIGNING_RECRUITER):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": SIGNING_RECRUITER,
					"first_name": "Signing",
					"last_name": "Recruiter",
					"send_welcome_email": 0,
				}
			).insert()
		cls.departments = ["_Test Arrival Department A", "_Test Arrival Department B"]

	def make_ccp(self, candidate_name, department=None):
		return frappe.get_doc(
			{
				"doctype": "Candidate Country Process",
				"candidate_name": candidate_name,
				"agency_country_process": self.agency_country_process,
				"start_date": "2026-10-01",
				"department": department,
			}
		).insert()

	def make_overseas_arrival(self, ccp, department=None):
		return frappe.get_doc(
			{
				"doctype": "Arrival and Deployment",
				"candidate_country_process": ccp.name,
				"arrival_date": "2026-10-20",
				"ticket_attachment": "/private/files/test_ticket.pdf",
				"recruiter": SIGNING_RECRUITER,
				"onboarding_officer": "Administrator",
				"department": department,
			}
		).insert()

	def test_submitting_to_onboarding_sets_the_submitter_as_recruiter_and_the_ccp_to_arriving(self):
		ccp = self.make_ccp("Test Arriving On Submit")
		arrival = self.make_overseas_arrival(ccp)

		arrival.workflow_state = "Pending Onboarding"
		with patch("frappe.enqueue"):
			arrival.save()

		self.assertEqual(arrival.recruiter, "Administrator")
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "Arriving")

	def test_submitting_to_onboarding_leaves_a_closed_ccp_alone(self):
		ccp = self.make_ccp("Test Closed CCP On Submit")
		arrival = self.make_overseas_arrival(ccp)
		frappe.db.set_value("Candidate Country Process", ccp.name, "status", "on Hold")

		arrival.workflow_state = "Pending Onboarding"
		with patch("frappe.enqueue"):
			arrival.save()

		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "on Hold")

	def test_department_on_the_ccp_wins_and_locks_the_arrival(self):
		ccp = self.make_ccp("Test CCP Department Wins", department=self.departments[0])
		arrival = self.make_overseas_arrival(ccp)

		arrival.department = self.departments[1]
		arrival.save()
		arrival.run_method("onload")

		self.assertEqual(arrival.department, self.departments[0])
		self.assertEqual(arrival.get_onload().ccp_department, self.departments[0])

	def test_a_typed_department_saves_on_the_ccp_and_reaches_the_arrival(self):
		ccp = self.make_ccp("Test Typed Department", department="Security Guards - Avenues Mall")
		arrival = self.make_overseas_arrival(ccp)

		self.assertFalse(frappe.db.exists("Department", "Security Guards - Avenues Mall"))
		self.assertEqual(arrival.department, "Security Guards - Avenues Mall")

	def test_department_entered_on_the_arrival_fills_a_blank_ccp(self):
		ccp = self.make_ccp("Test Arrival Department Fills CCP")
		arrival = self.make_overseas_arrival(ccp, department=self.departments[1])

		self.assertEqual(arrival.department, self.departments[1])
		self.assertEqual(
			frappe.db.get_value("Candidate Country Process", ccp.name, "department"), self.departments[1]
		)

	def test_patch_moves_in_process_ccps_with_a_submitted_arrival_to_arriving(self):
		from one_fm.patches.v15_0 import set_ccp_arriving_for_submitted_arrivals

		submitted = self.make_ccp("Test Patch Submitted")
		draft = self.make_ccp("Test Patch Draft")
		arrival = self.make_overseas_arrival(submitted)
		arrival.workflow_state = "Pending Onboarding"
		with patch("frappe.enqueue"):
			arrival.save()
		# As it was before submitting set Arriving
		frappe.db.set_value("Candidate Country Process", submitted.name, "status", "In Process")
		self.make_overseas_arrival(draft)

		set_ccp_arriving_for_submitted_arrivals.execute()

		self.assertEqual(frappe.db.get_value("Candidate Country Process", submitted.name, "status"), "Arriving")
		self.assertEqual(frappe.db.get_value("Candidate Country Process", draft.name, "status"), "In Process")


class TestBulkEditArrivalDate(FrappeTestCase):
	def test_list_edit_is_on_and_sets_one_arrival_date_on_every_selected_arrival(self):
		from frappe.desk.doctype.bulk_update.bulk_update import submit_cancel_or_update_docs

		from one_fm.patches.v15_0 import allow_bulk_edit_on_ccp_and_arrival_list_views

		allow_bulk_edit_on_ccp_and_arrival_list_views.execute()
		arrivals = [_make_arrival(f"Test Bulk Edit Date {i}") for i in range(3)]

		# Bulk update commits after every record, which would keep the test data on the site.
		with patch.object(frappe.db, "commit"):
			failed = submit_cancel_or_update_docs(
				"Arrival and Deployment",
				[arrival.name for arrival in arrivals],
				action="update",
				data={"arrival_date": "2026-11-05"},
			)

		self.assertEqual(failed, [])
		self.assertEqual(frappe.db.get_value("List View Settings", "Arrival and Deployment", "allow_edit"), 1)
		self.assertEqual(frappe.db.get_value("List View Settings", "Candidate Country Process", "allow_edit"), 1)
		for arrival in arrivals:
			self.assertEqual(str(frappe.db.get_value("Arrival and Deployment", arrival.name, "arrival_date")), "2026-11-05")


class TestRecruiterDeletesArrival(FrappeTestCase):
	def make_ccp(self, candidate_name):
		from one_fm.one_fm.doctype.candidate_country_process.test_candidate_country_process import (
			make_agency_country_process,
			make_ccp_doc,
		)

		return (
			make_ccp_doc([{"process_name": "Arrival & Deployment", "duration_in_days": 5, "status": "Pending"}])
			.update({"agency_country_process": make_agency_country_process(), "candidate_name": candidate_name})
			.insert()
		)

	def submit_arrival(self, ccp, candidate_name, workflow_state="Pending Onboarding"):
		ard = _make_arrival(candidate_name)
		frappe.db.set_value(
			"Arrival and Deployment",
			ard.name,
			{"candidate_country_process": ccp.name, "workflow_state": workflow_state},
		)
		return ard.name

	def test_deleting_an_arrival_removes_its_todos(self):
		ard = _make_arrival("Test Delete Removes ToDo")
		ard.workflow_state = "Pending Onboarding"
		ard.save()
		self.assertEqual(_open_assignees(ard), {"Administrator"})

		frappe.delete_doc("Arrival and Deployment", ard.name)

		self.assertFalse(frappe.db.exists("ToDo", {"reference_type": ard.doctype, "reference_name": ard.name}))

	def test_deleting_an_overseas_arrival_frees_the_ccp_and_replans_its_step(self):
		ccp = self.make_ccp("_Test Delete Arrival Replans")
		arrival = self.submit_arrival(ccp, "Test Delete Frees CCP Row")
		row = ccp.agency_process_details[0]
		row.db_set(
			{
				"reference_type": "Arrival and Deployment",
				"reference_name": arrival,
				"status": "Arriving",
				"actual_date": "2026-10-20",
			}
		)
		frappe.db.set_value("Candidate Country Process", ccp.name, "status", "Arriving")

		frappe.delete_doc("Arrival and Deployment", arrival)

		row.reload()
		self.assertEqual((row.reference_name, row.status, row.actual_date), (None, "Pending", None))
		# With no arrival date the step is planned again from today, and the Live Plan ETA follows it
		self.assertEqual(row.live_plan_date, frappe.utils.getdate())
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "live_plan_eta"), frappe.utils.getdate())
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "In Process")

	def test_ccp_stays_arriving_while_another_submitted_arrival_holds_it(self):
		ccp = self.make_ccp("_Test Delete Arrival Sibling")
		first = self.submit_arrival(ccp, "Test Delete First Of Two")
		second = self.submit_arrival(ccp, "Test Delete Second Of Two", workflow_state="Onboarding Confirmed")
		draft = self.submit_arrival(ccp, "Test Delete Draft", workflow_state="Draft")
		frappe.db.set_value("Candidate Country Process", ccp.name, "status", "Arriving")

		frappe.delete_doc("Arrival and Deployment", draft)
		frappe.delete_doc("Arrival and Deployment", first)
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "Arriving")

		frappe.delete_doc("Arrival and Deployment", second)
		self.assertEqual(frappe.db.get_value("Candidate Country Process", ccp.name, "status"), "In Process")

	def test_recruiter_cannot_delete_a_finished_arrival(self):
		from one_fm.one_fm.doctype.arrival_and_deployment.arrival_and_deployment import has_permission

		ard = frappe.new_doc("Arrival and Deployment")
		with patch("frappe.get_roles", return_value=["Recruiter"]):
			for state in ("Pending Onboarding", "Onboarding Confirmed", "Pick Up Arranged"):
				ard.workflow_state = state
				self.assertIsNone(has_permission(ard, "delete", user=TRANSPORTATION_USER))
			for state in ("Arrived", "Joined", "Did Not Arrive"):
				ard.workflow_state = state
				self.assertFalse(has_permission(ard, "delete", user=TRANSPORTATION_USER))
				self.assertIsNone(has_permission(ard, "write", user=TRANSPORTATION_USER))

		with patch("frappe.get_roles", return_value=["Recruiter", "Recruitment Manager"]):
			self.assertIsNone(has_permission(ard, "delete", user=TRANSPORTATION_USER))

	def test_patch_only_adds_delete_to_existing_custom_docperm_rows(self):
		from one_fm.patches.v15_0 import allow_recruiter_to_delete_arrivals

		frappe.db.delete("Custom DocPerm", {"parent": "Arrival and Deployment", "role": "Senior Recruiter"})
		for role in ("Recruiter", "HR User"):
			if not frappe.db.exists("Custom DocPerm", {"parent": "Arrival and Deployment", "role": role, "permlevel": 0}):
				frappe.get_doc(
					{
						"doctype": "Custom DocPerm",
						"parent": "Arrival and Deployment",
						"parenttype": "DocType",
						"parentfield": "permissions",
						"role": role,
						"permlevel": 0,
						"read": 1,
						"write": 1,
					}
				).insert()

		allow_recruiter_to_delete_arrivals.execute()
		allow_recruiter_to_delete_arrivals.execute()

		perm = {"parent": "Arrival and Deployment", "permlevel": 0}
		self.assertEqual(frappe.db.get_value("Custom DocPerm", {**perm, "role": "Recruiter"}, "delete"), 1)
		self.assertFalse(frappe.db.get_value("Custom DocPerm", {**perm, "role": "HR User"}, "delete"))
		self.assertFalse(frappe.db.exists("Custom DocPerm", {"parent": "Arrival and Deployment", "role": "Senior Recruiter"}))
