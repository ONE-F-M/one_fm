import frappe
from frappe import _
from frappe.utils import cint, cstr, strip_html
from one_fm.api.v1.utils import response

DEFAULT_PAGE_LENGTH = 20


def _get_app_path(document_type: str = None, document_name: str = None, category: str = None) -> str:
    """Return the in-app (/app) address a notification opens, or an empty string
    when the notification has no app screen."""
    if document_type == "Leave Application" and document_name:
        return "/app/leave-application/{0}".format(document_name)
    if document_type == "Shift Request" and document_name:
        return "/app/shift-request/{0}".format(document_name)
    if document_type == "Employee Resignation":
        return "/app/employee-resignation"
    if category == "Attendance":
        return "/app/employee-checkin"
    return ""


def _mobile_log_filters(**extra) -> dict:
    filters = {"for_user": frappe.session.user, "one_fm_mobile_app": 1}
    filters.update(extra)
    return filters


@frappe.whitelist()
def get_notification_list(start: int = 0, page_length: int = DEFAULT_PAGE_LENGTH) -> dict:
    """Return a page of the session user's mobile notifications, newest first.

    Args:
        start (int): Number of rows to skip. Defaults to 0.
        page_length (int): Rows per page. Defaults to 20.

    Returns:
        dict: {
            message (str): Brief message indicating the response,
            status_code (int): Status code of response,
            data (List[dict]): [
                {
                    name, title, subject, category, creation, read,
                    document_type, document_name, app_path
                },
            ] - an empty list when there are no notifications,
            error (str): Any error handled.
        }
    """
    try:
        start = max(cint(start), 0)
        page_length = cint(page_length)
        if page_length <= 0:
            page_length = DEFAULT_PAGE_LENGTH

        notification_list = frappe.get_list(
            "Notification Log",
            filters=_mobile_log_filters(),
            fields=["name", "title", "subject", "category", "creation", "read",
                    "document_type", "document_name"],
            order_by="creation desc, name desc",
            start=start,
            page_length=page_length,
        )

        result = []
        for notification in notification_list:
            result.append({
                "name": notification.name,
                "title": notification.title,
                "subject": notification.subject,
                "category": notification.category,
                "creation": notification.creation,
                "read": cint(notification.read),
                "document_type": notification.document_type,
                "document_name": notification.document_name,
                "app_path": _get_app_path(
                    notification.document_type, notification.document_name, notification.category
                ),
            })

        response("Success", 200, result)
        # response() skips falsy data, but the app expects an empty list to render its empty state.
        frappe.local.response["data"] = result
        return

    except Exception as error:
        frappe.log_error(
            title=f"Mobile API: notification.get_notification_list | {frappe.session.user}",
            message=frappe.get_traceback(),
        )
        frappe.db.commit()
        return response(_("Something Went Wrong"), 500, None,
                        strip_html(cstr(error)) or type(error).__name__)


@frappe.whitelist(methods=["POST"])
def mark_notification_read(name: str = None, all: int = 0) -> dict:
    """Mark the session user's notification(s) as read.

    Args:
        name (str): Notification Log to mark read. It must belong to the session user.
        all (int): 1 to mark all of the session user's mobile notifications as read.

    Returns:
        dict: {message (str), status_code (int), data (dict), error (str)}
        403 is returned when the log belongs to another user; nothing is changed.
    """
    try:
        if cint(all):
            frappe.db.set_value(
                "Notification Log", _mobile_log_filters(read=0), "read", 1, update_modified=False
            )
            return response("Success", 200, {"all": 1})

        if not name:
            return response(_("Missing Notification"), 400, None,
                            _("Please provide a notification name, or set all to 1."))

        if not isinstance(name, str):
            return response(_("Invalid Notification"), 400, None,
                            _("Please provide a valid notification name."))

        for_user = frappe.db.get_value("Notification Log", name, "for_user")
        if for_user is None:
            return response(_("Not Found"), 404, None, _("This notification does not exist."))

        if for_user != frappe.session.user:
            return response(_("Forbidden"), 403, None,
                            _("You can only mark your own notifications as read."))

        frappe.db.set_value("Notification Log", name, "read", 1, update_modified=False)
        return response("Success", 200, {"name": name})

    except Exception as error:
        frappe.log_error(
            title=f"Mobile API: notification.mark_notification_read | {frappe.session.user}",
            message=frappe.get_traceback(),
        )
        frappe.db.commit()
        return response(_("Something Went Wrong"), 500, None,
                        strip_html(cstr(error)) or type(error).__name__)


@frappe.whitelist()
def get_unread_notification_count() -> dict:
    """Return the number of unread mobile notifications of the session user.

    Returns:
        dict: {message (str), status_code (int), data (dict): {count (int)}, error (str)}
    """
    try:
        count = frappe.db.count("Notification Log", _mobile_log_filters(read=0))
        return response("Success", 200, {"count": count})

    except Exception as error:
        frappe.log_error(
            title=f"Mobile API: notification.get_unread_notification_count | {frappe.session.user}",
            message=frappe.get_traceback(),
        )
        frappe.db.commit()
        return response(_("Something Went Wrong"), 500, None,
                        strip_html(cstr(error)) or type(error).__name__)
