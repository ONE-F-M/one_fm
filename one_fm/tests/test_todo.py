import unittest
from unittest.mock import patch, MagicMock, call
from frappe.tests.utils import FrappeTestCase

# python


import one_fm.overrides.todo as todo_mod
from one_fm import hooks as one_fm_hooks

class TestToDoOverrides(FrappeTestCase):
    def setUp(self):
        self.doc = MagicMock()
        self.doc.is_new.return_value = False
        self.doc.doctype = "ToDo"
        self.doc.name = "TODO-001"
        self.doc.status = "Open"
        self.doc.assigned_by = "user1"
        self.doc.allocated_to = "user2"
        self.doc.reference_type = "Task"
        self.doc.reference_name = "TASK-001"
        self.doc.description = "<p>Test Description</p>"
        self.doc.creation = "2024-06-01"
        self.doc.date = "2024-06-10"
        self.doc.custom_google_task_title = ""
        self.doc.custom_google_task_id = ""
        self.doc.type = ""
        self.doc.notify_allocated_to_via_email = True
        self.doc.custom_source = "ERPNext"
        self.doc.get_doc_before_save.return_value = None

    @patch("one_fm.overrides.todo.set_todo_type_from_refernce_doc")
    @patch("one_fm.overrides.todo.validate_google_task_title")
    def test_validate_todo_calls_all(self, mock_val_title, mock_set_type):
        todo_mod.validate_todo(self.doc, "on_update")
        mock_set_type.assert_called_once_with(self.doc)
        mock_val_title.assert_called_once_with(self.doc)

    @patch("frappe.db.get_value")
    @patch("one_fm.overrides.todo.convert_html_to_plain_text")
    def test_validate_google_task_title_sets_title(self, mock_convert, mock_get_value):
        # Already set
        self.doc.custom_google_task_title = "Already Set"
        todo_mod.validate_google_task_title(self.doc)
        self.assertEqual(self.doc.custom_google_task_title, "Already Set")

        # Task reference
        self.doc.custom_google_task_title = ""
        self.doc.reference_type = "Task"
        self.doc.reference_name = "TASK-001"
        mock_get_value.return_value = "Task Subject"
        todo_mod.validate_google_task_title(self.doc)
        self.assertEqual(self.doc.custom_google_task_title, "Task Subject")

        # Other reference
        self.doc.custom_google_task_title = ""
        self.doc.reference_type = "Project"
        self.doc.reference_name = "PROJ-001"
        todo_mod.validate_google_task_title(self.doc)
        self.assertIn("Action required for Project", self.doc.custom_google_task_title)

        # No reference
        self.doc.custom_google_task_title = ""
        self.doc.reference_type = None
        self.doc.reference_name = None
        mock_convert.return_value = "Plain text"
        todo_mod.validate_google_task_title(self.doc)
        self.assertEqual(self.doc.custom_google_task_title, "Plain text")

    @patch("frappe.get_meta")
    @patch("frappe.db.get_value")
    def test_set_todo_type_from_refernce_doc(self, mock_get_value, mock_get_meta):
        # With type field
        self.doc.reference_type = "Project"
        self.doc.reference_name = "PROJ-001"
        meta = MagicMock()
        meta.has_field.return_value = True
        mock_get_meta.return_value = meta
        mock_get_value.return_value = "Bug"
        todo_mod.set_todo_type_from_refernce_doc(self.doc)
        self.assertEqual(self.doc.type, "Bug")

        # Without type field
        meta.has_field.return_value = False
        todo_mod.set_todo_type_from_refernce_doc(self.doc)
        self.assertEqual(self.doc.type, "Action")

        # No reference
        self.doc.reference_type = None
        self.doc.reference_name = None
        self.doc.type = ""
        todo_mod.set_todo_type_from_refernce_doc(self.doc)
        self.assertEqual(self.doc.type, "")
    
    @patch("frappe.utils.get_url_to_form", side_effect=lambda doctype, name: f"/app/{doctype.lower()}/{name}")
    def test_create_description_for_google_todo(self, mock_get_url_to_form):
        # Only description
        self.doc.description = "<p>Desc</p>"
        self.doc.reference_type = None
        self.doc.reference_name = None
        with patch("one_fm.overrides.todo.convert_html_to_plain_text", return_value="Desc") as mock_convert:
            result = todo_mod.create_description_for_google_todo(self.doc)
            self.assertEqual(result, "Desc")

        # With reference
        self.doc.reference_type = "Task"
        self.doc.reference_name = "TASK-001"
        self.doc.name = "TODO-001"
        with patch("one_fm.overrides.todo.convert_html_to_plain_text", return_value="Desc") as mock_convert, \
            patch("frappe.utils.get_url_to_form", side_effect=lambda doctype, name: f"/app/{doctype.lower()}/{name}"):
            result = todo_mod.create_description_for_google_todo(self.doc)
            self.assertIn("Hey you can't update this task", result)
            self.assertIn("TODO-001", result)
            self.assertIn("TASK-001", result)

    def test_convert_html_to_plain_text(self):
        # Simple paragraph
        html = "<p>Hello</p>"
        result = todo_mod.convert_html_to_plain_text(html)
        self.assertIn("Hello", result)

        # Table
        html = "<table><tr><td>A</td><td>B</td></tr></table>"
        result = todo_mod.convert_html_to_plain_text(html)
        self.assertIn("A : B", result)
        self.assertIn("Details:", result)

        # No html
        html = "Just text"
        result = todo_mod.convert_html_to_plain_text(html)
        self.assertEqual(result, "Just text")

        # Exception
        with patch("one_fm.overrides.todo.BeautifulSoup", side_effect=Exception("fail")):
            with patch("frappe.log_error") as mock_log:
                result = todo_mod.convert_html_to_plain_text("<p>fail</p>")
                self.assertEqual(result, "Failed to parse content.")
                mock_log.assert_called()

    @patch("frappe.sendmail")
    @patch("frappe.db.get_value")
    @patch("frappe.session")
    @patch("frappe.render_template")
    @patch("one_fm.overrides.todo.sendemail") 
    @patch("one_fm.processor.is_user_id_company_prefred_email_in_employee", return_value={
    "prefered_contact_email": "Company Email",
    "prefered_email": "user2@example.com",
    "company_email": "user2@example.com",
    "personal_email": "user2@example.com",
    "status": "Active"
})
    def test_send_email_on_todo_created(self, mock_is_user_id_company_prefred_email_in_employee, mock_sendemail, mock_render, mock_session, mock_get_value, mock_sendmail):
        # notify_allocated_to_via_email False
        self.doc.notify_allocated_to_via_email = False
        todo_mod.send_email_on_todo_created(self.doc, "on_update")
        mock_sendemail.assert_not_called()

        # notify_allocated_to_via_email True, user_email == allocated_to
        self.doc.notify_allocated_to_via_email = True
        mock_get_value.return_value = "user2"
        mock_session.user = "user2"
        todo_mod.send_email_on_todo_created(self.doc, "on_update")
        mock_sendemail.assert_not_called()

        # notify_allocated_to_via_email True, user_email != allocated_to
        self.doc.notify_allocated_to_via_email = True
        mock_get_value.return_value = "user1@example.com"
        mock_session.user = "user1"
        self.doc.allocated_to = "user2@example.com"
        self.doc.reference_type = "Task"
        self.doc.reference_name = "TASK-001"
        self.doc.name = "TODO-001"
        mock_render.return_value = "Rendered Message"
        todo_mod.send_email_on_todo_created(self.doc, "on_update")

        mock_sendemail.assert_called_once()
        args, kwargs = mock_sendemail.call_args
        self.assertIn("user2@example.com", kwargs["recipients"])
        self.assertIn("Rendered Message", kwargs["message"])
        self.assertIn("A Task has been Created", kwargs["subject"])


class TestToDoProcessModelOwnership(FrappeTestCase):
    """Two process models own the ToDo edit, delete and Google Task creation paths."""

    def test_only_the_assignment_email_is_left_on_the_hooks(self):
        events = one_fm_hooks.doc_events["ToDo"]
        self.assertEqual(set(events), {"validate", "after_insert"})
        self.assertEqual(events["after_insert"], "one_fm.overrides.todo.send_email_on_todo_created")

    def test_map_replaced_functions_are_gone(self):
        for name in (
            "notify_todo_status_change",
            "update_google_task_on_todo_status_change",
            "delete_google_task_on_todo_delete",
            "create_google_task_on_todo_creation",
            "create_google_task_on_todo_creation_in_erp",
        ):
            self.assertFalse(hasattr(todo_mod, name), name)


class TestLegacyGoogleTaskSync(FrappeTestCase):
    """The old Python sync (ONEFM General Setting button) follows the same rules as the Processa sync."""

    USER = "Administrator"

    def make_todo(self, status="Open", source="Google Task", reference_type=None, minutes_ago=0):
        import frappe
        from frappe.utils import add_to_date, now_datetime

        task_id = "gtask-" + frappe.generate_hash(length=10)
        todo = frappe.get_doc({
            "doctype": "ToDo",
            "name": frappe.generate_hash(length=10),
            "status": status,
            "description": "ERP description",
            "custom_google_task_title": "ERP title",
            "custom_google_task_id": task_id,
            "allocated_to": self.USER,
            "custom_source": source,
            "reference_type": reference_type,
        })
        todo.set_user_and_timestamp()
        todo.db_insert()
        frappe.db.set_value("ToDo", todo.name, "modified", add_to_date(now_datetime(), minutes=-minutes_ago), update_modified=False)
        return todo.name, task_id

    def google_task(self, task_id, status="needsAction", deleted=False, updated_minutes=0):
        from datetime import datetime, timedelta, timezone

        updated = datetime.now(timezone.utc) + timedelta(minutes=updated_minutes)
        task = {"id": task_id, "title": "Google title", "notes": "Google notes", "status": status,
                "updated": updated.strftime("%Y-%m-%dT%H:%M:%S.000Z")}
        if deleted:
            task["deleted"] = True
        return task

    def run_sync(self, *tasks, on_commit=None):
        service = MagicMock()
        service.tasks.return_value.list.return_value.execute.return_value = {"items": list(tasks)}
        # The sync commits before it reads a ToDo; keep the test inside its rollback
        with patch("one_fm.overrides.todo.get_google_task_service", return_value=service), \
                patch("one_fm.overrides.todo.frappe.db.commit", side_effect=on_commit):
            todo_mod.sync_google_tasks_for_users(user_emails=[self.USER])
        return service

    def google_updates(self, service):
        return [c.kwargs for c in service.tasks.return_value.update.call_args_list]

    def value(self, name, field):
        import frappe
        return frappe.db.get_value("ToDo", name, field)

    def test_closed_todo_keeps_status_when_google_task_is_older(self):
        name, task_id = self.make_todo(status="Closed")
        self.run_sync(self.google_task(task_id, updated_minutes=-30))
        self.assertEqual(self.value(name, "status"), "Closed")

    def test_closed_todo_takes_status_when_google_task_is_newer(self):
        name, task_id = self.make_todo(status="Closed", minutes_ago=60)
        self.run_sync(self.google_task(task_id, updated_minutes=0))
        self.assertEqual(self.value(name, "status"), "Open")

    def test_closed_erp_todo_stays_closed_when_its_task_was_reopened(self):
        # The sync's own warning edit makes the Google Task newer than the Closed ToDo
        for source, reference_type in (("ERPNext", None), ("ERP", "Residency Payment Request")):
            name, task_id = self.make_todo(status="Closed", source=source, reference_type=reference_type, minutes_ago=60)
            task = self.google_task(task_id, updated_minutes=0)
            task["title"] = "[Hey!! You cant do that, Close the task in ERPNext] - ERP title"
            service = self.run_sync(task)
            self.assertEqual(self.value(name, "status"), "Closed")
            updates = self.google_updates(service)
            self.assertEqual(len(updates), 1)
            self.assertEqual(updates[0]["task"], task_id)
            self.assertEqual(updates[0]["body"]["status"], "completed")
            self.assertEqual(updates[0]["body"]["title"], "ERP title")
            self.assertNotIn("user_email", updates[0]["body"])

    def test_closed_erp_todo_with_completed_task_is_left_alone(self):
        name, task_id = self.make_todo(status="Closed", source="ERP", reference_type="Task", minutes_ago=60)
        service = self.run_sync(self.google_task(task_id, status="completed", updated_minutes=0))
        self.assertEqual(self.value(name, "status"), "Closed")
        self.assertEqual(self.google_updates(service), [])

    def test_cancelled_erp_todo_stays_cancelled(self):
        name, task_id = self.make_todo(status="Cancelled", source="ERP", reference_type="Task", minutes_ago=60)
        service = self.run_sync(self.google_task(task_id, updated_minutes=0))
        self.assertEqual(self.value(name, "status"), "Cancelled")
        self.assertEqual(self.google_updates(service), [])

    def test_todo_closed_while_the_job_runs_gets_no_warning(self):
        # The job started while the ToDo was Open; the user's close becomes visible at the commit
        import frappe
        name, task_id = self.make_todo(status="Open", source="ERP", reference_type="Task", minutes_ago=60)
        close = lambda: frappe.db.set_value("ToDo", name, "status", "Closed", update_modified=False)
        service = self.run_sync(self.google_task(task_id, status="completed"), on_commit=close)
        self.assertEqual(self.value(name, "status"), "Closed")
        self.assertEqual(self.google_updates(service), [])

    def test_open_erp_todo_completed_in_google_still_gets_the_warning(self):
        name, task_id = self.make_todo(status="Open", source="ERP", reference_type="Task")
        service = self.run_sync(self.google_task(task_id, status="completed"))
        self.assertEqual(self.value(name, "status"), "Open")
        updates = self.google_updates(service)
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["body"]["status"], "needsAction")
        self.assertTrue(updates[0]["body"]["title"].startswith("[Hey!!"))

    def test_deleted_google_task_does_not_flip_closed_todo(self):
        name, task_id = self.make_todo(status="Closed", minutes_ago=60)
        self.run_sync(self.google_task(task_id, deleted=True))
        self.assertEqual(self.value(name, "status"), "Closed")

    def test_erp_origin_todo_keeps_its_fields(self):
        for source, reference_type in (("ERPNext", None), ("Google Task", "Task")):
            name, task_id = self.make_todo(source=source, reference_type=reference_type)
            self.run_sync(self.google_task(task_id))
            self.assertEqual(self.value(name, "description"), "ERP description")
            self.assertEqual(self.value(name, "custom_google_task_title"), "ERP title")

    def test_google_origin_todo_takes_google_fields(self):
        name, task_id = self.make_todo(source="Google Task")
        self.run_sync(self.google_task(task_id))
        self.assertEqual(self.value(name, "description"), "Google notes")
        self.assertEqual(self.value(name, "custom_google_task_title"), "Google title")

    def test_deleted_unknown_google_task_creates_no_todo(self):
        import frappe
        self.run_sync(self.google_task("gtask-unknown-deleted", deleted=True))
        self.assertFalse(frappe.db.exists("ToDo", {"custom_google_task_id": "gtask-unknown-deleted"}))

    def test_missing_service_is_skipped(self):
        with patch("one_fm.overrides.todo.get_google_task_service", return_value=None), \
                patch("frappe.log_error") as log_error:
            todo_mod.sync_google_tasks_for_users(user_emails=[self.USER])
        log_error.assert_not_called()

    def test_per_user_sync_is_not_whitelisted(self):
        import frappe
        self.assertNotIn(todo_mod.sync_google_tasks_for_users, frappe.whitelisted)

    def test_settings_button_needs_system_manager(self):
        import frappe
        self.assertIn(todo_mod.sync_google_tasks_with_todos, frappe.whitelisted)
        # frappe.only_for lets every caller through while a test runs, so switch that off here
        frappe.flags.in_test = False
        try:
            with self.set_user("Guest"), patch("one_fm.overrides.todo.frappe.enqueue") as enqueue:
                self.assertRaises(frappe.PermissionError, todo_mod.sync_google_tasks_with_todos)
            enqueue.assert_not_called()
        finally:
            frappe.flags.in_test = True


class TestGoogleTaskService(FrappeTestCase):
    """A Google refusal is found once, skips the user for an hour and is logged at most once a day."""

    def setUp(self):
        import frappe
        frappe.cache.delete_keys("one_fm:google_tasks:")
        self.addCleanup(frappe.cache.delete_keys, "one_fm:google_tasks:")
        patches = {
            "has_account": patch("one_fm.overrides.todo.is_user_id_company_prefred_email_in_employee", return_value=True),
            "get_credentials": patch("one_fm.one_fm.google_credentials.get_credentials"),
            "build": patch("googleapiclient.discovery.build", return_value="SERVICE"),
            "info": patch("one_fm.one_fm.google_credentials.load_service_account_info",
                          return_value={"client_email": "sa@example.iam.gserviceaccount.com", "client_id": "1234567890"}),
            "log_error": patch("frappe.log_error"),
        }
        self.m = {name: p.start() for name, p in patches.items()}
        for p in patches.values():
            self.addCleanup(p.stop)

    def refuse_with(self, error):
        self.m["get_credentials"].return_value.refresh.side_effect = error

    def log_titles(self):
        return [c.kwargs.get("title") for c in self.m["log_error"].call_args_list]

    def test_token_ok_returns_the_service(self):
        self.assertEqual(todo_mod.get_google_task_service("a@one-fm.com"), "SERVICE")
        self.m["get_credentials"].assert_called_once_with([todo_mod.GOOGLE_TASKS_SCOPE], subject="a@one-fm.com")
        self.m["log_error"].assert_not_called()

    def test_everyone_refused_gives_one_admin_message_a_day(self):
        from google.auth.exceptions import RefreshError
        self.refuse_with(RefreshError("unauthorized_client: Client is unauthorized to retrieve access tokens"))
        for user in ("a@one-fm.com", "b@one-fm.com", "c@one-fm.com"):
            self.assertIsNone(todo_mod.get_google_task_service(user))
        self.assertEqual(self.log_titles(), ["Google Tasks: permission missing for the ONE FM service account"])
        message = self.m["log_error"].call_args.kwargs["message"]
        self.assertIn("1234567890", message)
        self.assertIn(todo_mod.GOOGLE_TASKS_SCOPE, message)

    def test_refused_user_is_skipped_for_the_pause(self):
        from google.auth.exceptions import RefreshError
        self.refuse_with(RefreshError("unauthorized_client"))
        todo_mod.get_google_task_service("a@one-fm.com")
        self.m["get_credentials"].reset_mock()
        self.assertIsNone(todo_mod.get_google_task_service("a@one-fm.com"))
        self.m["get_credentials"].assert_not_called()

    def test_one_refused_user_after_others_synced_is_logged_once_for_that_user(self):
        import frappe
        from google.auth.exceptions import RefreshError
        todo_mod.get_google_task_service("ok@one-fm.com")
        self.refuse_with(RefreshError("invalid_grant: Invalid email or User ID"))
        todo_mod.get_google_task_service("gone@one-fm.com")
        frappe.cache.delete_value(todo_mod._google_cache_key("refused", "gone@one-fm.com"))
        todo_mod.get_google_task_service("gone@one-fm.com")
        self.assertEqual(self.log_titles(), ["Google Tasks: Google refused gone@one-fm.com"])

    def test_unauthorized_client_after_someone_synced_is_a_user_problem(self):
        from google.auth.exceptions import RefreshError
        todo_mod.get_google_task_service("ok@one-fm.com")
        self.refuse_with(RefreshError("unauthorized_client"))
        todo_mod.get_google_task_service("other-domain@armor-services.com")
        self.assertEqual(self.log_titles(), ["Google Tasks: Google refused other-domain@armor-services.com"])

    def test_google_temporarily_down_still_returns_the_service(self):
        from google.auth.exceptions import RefreshError, TransportError
        for error in (RefreshError("internal_failure", retryable=True), TransportError("connection reset")):
            self.refuse_with(error)
            self.assertEqual(todo_mod.get_google_task_service("a@one-fm.com"), "SERVICE")
        self.m["log_error"].assert_not_called()

    def test_user_without_google_account_is_logged_once_a_day(self):
        self.m["has_account"].return_value = False
        for _ in range(3):
            self.assertIsNone(todo_mod.get_google_task_service("x@one-fm.com"))
        self.assertEqual(len(self.m["log_error"].call_args_list), 1)
        self.m["get_credentials"].assert_not_called()

    def test_missing_key_is_logged_once_a_day(self):
        self.m["get_credentials"].side_effect = Exception("No Google service account is configured")
        for user in ("a@one-fm.com", "b@one-fm.com"):
            self.assertIsNone(todo_mod.get_google_task_service(user))
        self.assertEqual(self.log_titles(), ["Error reading Google credentials"])
