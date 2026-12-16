import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime

from one_fm.api.v1.notification import (
    _get_app_path,
    get_notification_list,
    get_unread_notification_count,
    mark_notification_read,
)

OTHER_USER = "Guest"


def make_log(for_user, subject, minutes_ago=0, document_type=None, document_name=None,
             category=None, read=0, mobile=1):
    """Create a Notification Log row by hand, without running the controller
    (which would send emails / pushes)."""
    creation = add_to_date(now_datetime(), minutes=-minutes_ago)
    doc = frappe.get_doc({
        "doctype": "Notification Log",
        "name": frappe.generate_hash(length=10),
        "for_user": for_user,
        "subject": subject,
        "title": subject,
        "type": "Alert",
        "read": read,
        "one_fm_mobile_app": mobile,
        "category": category,
        "document_type": document_type,
        "document_name": document_name,
        "owner": "Administrator",
        "modified_by": "Administrator",
        "creation": creation,
        "modified": creation,
        "docstatus": 0,
    })
    doc.db_insert()
    return doc.name


class TestMobileNotificationList(FrappeTestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        frappe.db.delete("Notification Log", {"for_user": ["in", ["Administrator", OTHER_USER]]})
        frappe.local.response = frappe._dict()

    def tearDown(self):
        frappe.set_user("Administrator")

    def _call(self, fn, *args, **kwargs):
        frappe.local.response = frappe._dict()
        fn(*args, **kwargs)
        return frappe.local.response

    def test_paging_returns_older_rows_on_page_2(self):
        for i in range(25):
            make_log("Administrator", "n{0}".format(i), minutes_ago=i)

        page1 = self._call(get_notification_list)
        self.assertEqual(page1["status_code"], 200)
        self.assertEqual(len(page1["data"]), 20)
        self.assertEqual(page1["data"][0]["title"], "n0")

        page2 = self._call(get_notification_list, start=20, page_length=20)
        self.assertEqual([row["title"] for row in page2["data"]], ["n20", "n21", "n22", "n23", "n24"])

    def test_row_fields(self):
        name = make_log("Administrator", "Leave", document_type="Leave Application",
                        document_name="HR-LAP-1")
        data = self._call(get_notification_list)["data"]
        self.assertEqual(len(data), 1)
        row = data[0]
        for key in ("name", "title", "subject", "category", "creation", "read",
                    "document_type", "document_name", "app_path"):
            self.assertIn(key, row)
        self.assertEqual(row["name"], name)
        self.assertEqual(row["read"], 0)
        self.assertEqual(row["app_path"], "/app/leave-application/HR-LAP-1")
        self.assertEqual(row["body"], row["subject"])
        self.assertEqual(row["time"], row["creation"].strftime("%Y-%m-%d %H:%M:%S"))

    def test_only_own_mobile_logs_listed(self):
        make_log("Administrator", "mine")
        make_log("Administrator", "not mobile", mobile=0)
        make_log(OTHER_USER, "theirs")
        data = self._call(get_notification_list)["data"]
        self.assertEqual([row["title"] for row in data], ["mine"])

    def test_app_path_for_each_known_type(self):
        self.assertEqual(_get_app_path("Leave Application", "HR-LAP-1"), "/app/leave-application/HR-LAP-1")
        self.assertEqual(_get_app_path("Shift Request", "SH-REQ-1"), "/app/shift-request/SH-REQ-1")
        self.assertEqual(_get_app_path("Employee Resignation", "RES-1"), "/app/employee-resignation")
        self.assertEqual(_get_app_path(None, None, "Attendance"), "/app/employee-checkin")
        self.assertEqual(_get_app_path("ToDo", "TD-1", "Other"), "")
        self.assertEqual(_get_app_path(None, None, None), "")

    def test_empty_list_when_none(self):
        result = self._call(get_notification_list)
        self.assertEqual(result["status_code"], 200)
        self.assertEqual(result["data"], [])

    def test_marking_other_users_log_returns_403_and_stays_unread(self):
        name = make_log(OTHER_USER, "theirs")
        result = self._call(mark_notification_read, name=name)
        self.assertEqual(result["status_code"], 403)
        self.assertEqual(frappe.db.get_value("Notification Log", name, "read"), 0)

    def test_unread_count_drops_after_marking_one_read(self):
        first = make_log("Administrator", "a", document_type="Leave Application", document_name="HR-LAP-1")
        make_log("Administrator", "b", category="Attendance")
        make_log(OTHER_USER, "theirs")

        self.assertEqual(self._call(get_unread_notification_count)["data"]["count"], 2)

        result = self._call(mark_notification_read, name=first)
        self.assertEqual(result["status_code"], 200)
        self.assertEqual(frappe.db.get_value("Notification Log", first, "read"), 1)
        self.assertEqual(self._call(get_unread_notification_count)["data"]["count"], 1)

    def test_mark_all_read_only_touches_own_mobile_logs(self):
        make_log("Administrator", "a")
        make_log("Administrator", "b")
        other = make_log(OTHER_USER, "theirs")
        self._call(mark_notification_read, all=1)
        self.assertEqual(self._call(get_unread_notification_count)["data"]["count"], 0)
        self.assertEqual(frappe.db.get_value("Notification Log", other, "read"), 0)
