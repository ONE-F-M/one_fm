import json
import frappe
from frappe.utils import convert_utc_to_system_timezone, get_datetime, get_url_to_form, getdate
from bs4 import BeautifulSoup
from datetime import datetime,timezone, timedelta
from one_fm.processor import is_user_id_company_prefred_email_in_employee, sendemail

def delete_linked_todos(doc, method):
    todos = frappe.get_all("ToDo", filters={
        "reference_type": doc.doctype,
        "reference_name": doc.name
    }, pluck="name")

    for todo in todos:
        frappe.delete_doc("ToDo", todo, force=1)

def validate_todo(doc, method):
    set_todo_type_from_refernce_doc(doc)
    validate_google_task_title(doc)

def validate_google_task_title(doc):
    """Set a meaningful Google Task title for the ToDo if not already set."""
    if doc.custom_google_task_title:
        return
    if doc.reference_type == "Task" and doc.reference_name:
        doc.custom_google_task_title = frappe.db.get_value("Task", doc.reference_name, "subject")
    elif doc.reference_type and doc.reference_name:
        doc.custom_google_task_title = f"Action required for {doc.reference_type} - {doc.reference_name}"
    else:
        doc.custom_google_task_title = convert_html_to_plain_text(doc.description)[:100]

def set_todo_type_from_refernce_doc(doc):
    """Set the ToDo type from the referenced document, or default to 'Action'."""
    if not (doc.reference_type and doc.reference_name):
        return    
    if doc.reference_type in ["Project", "Task"]:
        meta = frappe.get_meta(doc.reference_type)
        if meta.has_field("type"):
            doc.type = frappe.db.get_value(doc.reference_type, doc.reference_name, "type")
            if doc.type not in ["Action", "Process", "Project"]:
                doc.type = "Action"
            return
    doc.type = "Action"

def is_google_task_synchronization_enabled():
    return frappe.db.get_single_value("ONEFM General Setting", "google_task_synchronization_enabled")

GOOGLE_TASKS_SCOPE = "https://www.googleapis.com/auth/tasks"
# A user Google refused is not asked again for this long, so a fix in the Google Admin console
# takes effect within the hour instead of the next day.
GOOGLE_REFUSAL_PAUSE_SECONDS = 60 * 60
DAY_SECONDS = 24 * 60 * 60


def _google_cache_key(*parts):
    # Every key is written with an expiry, so read it with expires=True: that skips the
    # per-request copy, which a write with an expiry does not update.
    return "one_fm:google_tasks:" + ":".join(str(p) for p in parts)


def _log_google_error_once_a_day(key, title, message):
    """Write an Error Log for this key at most once a day."""
    cache_key = _google_cache_key("logged", frappe.utils.today(), key)
    if frappe.cache.get_value(cache_key, expires=True):
        return
    frappe.cache.set_value(cache_key, 1, expires_in_sec=DAY_SECONDS)
    frappe.log_error(title=title, message=message)


def _google_refused(employee_email, error):
    """Remember that Google refused this user, and report it at most once a day.

    unauthorized_client means the service account itself is not allowed to act for users with
    the Tasks scope. While nobody has synced today, that is a missing permission, so one message
    for the administrator is written instead of one per user.
    """
    frappe.cache.set_value(
        _google_cache_key("refused", employee_email), 1, expires_in_sec=GOOGLE_REFUSAL_PAUSE_SECONDS
    )
    text = str(error)
    nobody_synced_today = not frappe.cache.get_value(_google_cache_key("ok", frappe.utils.today()), expires=True)
    if "unauthorized_client" in text and nobody_synced_today:
        from one_fm.one_fm.google_credentials import load_service_account_info

        try:
            info = load_service_account_info()
            account = "{0} (client ID {1})".format(info.get("client_email"), info.get("client_id"))
        except Exception:
            account = "the ONE FM service account"
        _log_google_error_once_a_day(
            "permission_missing",
            "Google Tasks: permission missing for the ONE FM service account",
            "Google refused {2} for Google Tasks, and no user has synced today. If every user is "
            "refused, the service account is not allowed to act for users: in the Google Admin "
            "console, under Security > Access and data control > API controls > Domain-wide "
            "delegation, add {0} with the scope {1}. Google said: {3}".format(
                account, GOOGLE_TASKS_SCOPE, employee_email, text
            ),
        )
    else:
        _log_google_error_once_a_day(
            "refused:" + employee_email,
            "Google Tasks: Google refused {0}".format(employee_email),
            text,
        )


def get_google_task_service(employee_email):
    """Return Google Tasks API service for the given employee email, or None when there is none.

    The access token is fetched here, so a refusal from Google shows up once in this function
    instead of in every caller. A refused user is skipped for an hour and each problem is logged
    at most once a day. A network failure still returns the service, so the caller's own error
    handling (and its retry) runs as before.
    """
    if not employee_email or not is_user_id_company_prefred_email_in_employee(employee_email):
        _log_google_error_once_a_day(
            "no_account:" + str(employee_email),
            "Google Task Service Error - Employee Email: {0}".format(employee_email),
            "Employee {0} does not have a Google account associated.".format(employee_email),
        )
        return None

    if frappe.cache.get_value(_google_cache_key("refused", employee_email), expires=True):
        return None

    # Key from ONEFM General Setting > Google > Service Account JSON, falling
    # back to private/files/gcp.json for sites still carrying the file.
    from google.auth.exceptions import RefreshError, TransportError
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    from one_fm.one_fm.google_credentials import get_credentials

    try:
        credentials = get_credentials([GOOGLE_TASKS_SCOPE], subject=employee_email)
    except Exception as e:
        _log_google_error_once_a_day("credentials", "Error reading Google credentials", str(e))
        return None

    try:
        credentials.refresh(Request())
    except RefreshError as e:
        if getattr(e, "retryable", False):
            pass  # Google's token service is down for now; let the caller's retry handle it
        else:
            _google_refused(employee_email, e)
            return None
    except TransportError:
        pass  # no connection to Google; let the caller's retry handle it
    else:
        frappe.cache.set_value(_google_cache_key("ok", frappe.utils.today()), 1, expires_in_sec=DAY_SECONDS)

    return build("tasks", "v1", credentials=credentials, cache_discovery=False)

def queue_google_task_retry(todo, action, error):
    """Keep a Google Tasks action that failed because Google was unavailable, for a later retry.

    Called from the ToDo Processa scripts' except blocks. Returns True when the action was queued,
    False when the error is not a service outage (the script then handles it as before).
    """
    from one_fm.one_fm.doctype.google_task_sync_retry.google_task_sync_retry import queue_retry

    return queue_retry(todo, action, error)

def create_description_for_google_todo(doc):
    """Generate a plain text description for Google Task from ToDo details."""
    try:
        task_notes = convert_html_to_plain_text(doc.description)
    except Exception:
        task_notes = doc.description
    if doc.reference_type and doc.reference_name:
        todo_reference = get_url_to_form("Todo", doc.name) if doc.name else ""
        todo_doc_type = doc.reference_type or ""
        todo_reference_link = get_url_to_todo_reference_doc(todo_doc_type, doc.reference_name) if doc.reference_name else ""
        warning_msg = f"""
        Hey you can't update this task on Google Task, Close the task in ERPNext

        ToDo Reference: {todo_reference}
        Reference DocType: {todo_doc_type}
        Reference Name: {todo_reference_link}
        """
        if warning_msg not in task_notes:
            task_notes += warning_msg
    return task_notes

def convert_html_to_plain_text(html_content):
    """Convert HTML content to plain text for Google Task notes."""
    try:
        soup = BeautifulSoup(html_content, "html.parser")
        paragraphs = [p.get_text(strip=True) for p in soup.find_all("p") if p.get_text(strip=True)]
        text_output = "\n".join(paragraphs)
        table = soup.find("table")
        if not text_output and not table:
            return html_content
        if table:
            rows = table.find_all("tr")
            table_content = "\n".join(
                " : ".join(td.get_text(strip=True) for td in row.find_all('td')) for row in rows
            )
            text_output += "\n\nDetails:\n" + table_content + "\n"
        return text_output
    except Exception as e:
        frappe.log_error(message=str(e), title="Error converting HTML to plain text")
        return "Failed to parse content."


def get_mapped_status_from_google_task(task):
    """
        Map google task status to ERP ToDo status
    """
    if task.get("deleted"):
        return "Cancelled"
    if task.get("status") == "completed":
        return "Closed"
    return "Open"

def is_erp_origin_todo(todo):
    """A ToDo made in ERP (it has a reference, or its source is not Google Task) owns its own fields."""
    return bool(todo.reference_type) or todo.custom_source != "Google Task"


def complete_google_task_of_closed_todo(todo, google_task, user_email):
    """Mark the Google Task of a Closed ERP ToDo completed again, with the ToDo's own title.

    The task can be open while the ToDo is Closed when a sync run read the ToDo just before the
    user closed it and answered the completed task with its "close it in ERPNext" warning.
    """
    if (todo.status != "Closed" or not is_erp_origin_todo(todo)
            or google_task.get("deleted") or google_task.get("status") == "completed"):
        return
    service = get_google_task_service(user_email)
    if not service:
        return
    body = {key: value for key, value in google_task.items() if key != "user_email"}
    body.update({"status": "completed", "title": todo.custom_google_task_title or todo.name})
    service.tasks().update(tasklist="@default", task=google_task["id"], body=body).execute()


def resolve_status_for_terminal_todo(todo, google_task, mapped_status):
    """The status the sync may give a ToDo, read before anything is written to it.

    A Closed or Cancelled ToDo keeps its status when it was made in ERP, when its Google Task was
    deleted, or when its Google Task was not changed after the ToDo (Google "updated" is UTC,
    ToDo "modified" is system time). The sync itself edits the Google Task of an ERP ToDo, so a
    newer Google Task says nothing about the user for those ToDos.
    """
    if todo.status not in ("Closed", "Cancelled"):
        return mapped_status
    if is_erp_origin_todo(todo) or google_task.get("deleted"):
        return todo.status
    google_updated = convert_utc_to_system_timezone(
        datetime.fromisoformat(google_task["updated"].replace("Z", "+00:00"))
    ).replace(tzinfo=None)
    if google_updated <= get_datetime(todo.modified):
        return todo.status
    return mapped_status


@frappe.whitelist(methods=["POST"])
def sync_google_tasks_with_todos():
    # The ONEFM General Setting button; it syncs every user, so only a System Manager may run it
    frappe.only_for("System Manager")
    try:
        # Skip if general trigger is not enabled
        if not is_google_task_synchronization_enabled():
            return

        active_users = frappe.get_all("User", {"enabled": 1})
        user_emails_having_google_account = [user.name for user in active_users if is_user_id_company_prefred_email_in_employee(user.name)]

        # Batching user emails in group of 5
        batch_size = 5
        for i in range(0, len(user_emails_having_google_account), batch_size):
            batch_user_emails = user_emails_having_google_account[i:i+batch_size]
            frappe.enqueue(sync_google_tasks_for_users, user_emails=batch_user_emails, is_async=True, timeout=600)

        return { "error": False, "message" : "Google Tasks synchronized successfully" }

    except Exception as e:
        frappe.log_error(message = str(e),title =  "Failed to sync google tasks to ERP ToDo")
        return { "error": True, "message" : str(e) }


def sync_google_tasks_for_users(user_emails=None, timedelta_kwargs=None):
    # Not whitelisted; it runs only as the background job queued above, or from a patch
    all_google_tasks = []

    # Iterate through user emails having google account and fetch each user's tasks
    for user_email in user_emails or []:
        try:
            service = get_google_task_service(user_email)
            if not service:
                continue

            if timedelta_kwargs is None:
                timedelta_kwargs = {"minutes": 5}

            time_ago = datetime.now(timezone.utc) - timedelta(**timedelta_kwargs)
            updated_min = time_ago.isoformat()

            results = service.tasks().list(tasklist="@default", showHidden=True, showDeleted=True, updatedMin=updated_min).execute()
            user_tasks = results.get("items", [])

            # Append user_email to each google_task for later use in allocated_to field
            for task in user_tasks:
                task["user_email"] = user_email

            all_google_tasks.extend(user_tasks)
        except Exception as e:
            frappe.log_error(message=str(e), title=f"Failed to fetch tasks for user {user_email}")

    # Iterate through all Google tasks and sync them to ERP ToDo
    for google_task in all_google_tasks:
        try:
            google_task_id = google_task["id"]

            todos = frappe.get_all("ToDo", filters={"custom_google_task_id": google_task_id}, limit=1)

            due_date_str = google_task.get("due", None)
            due_date = getdate(due_date_str) if due_date_str else None
            task_title = google_task.get("title", "")[:100]
            task_description = google_task.get("notes", "") or google_task.get("title", "")
            allocated_to = google_task.get("user_email", "")
            mapped_status = get_mapped_status_from_google_task(google_task)

            if todos:
                # This job reads every user's tasks in one transaction. Commit first, so the
                # ToDo is read as it is now and not as it was when the job started.
                frappe.db.commit()
                todo = frappe.get_doc("ToDo", todos[0]["name"])
                complete_google_task_of_closed_todo(todo, google_task, allocated_to)
                # Same rules as the Processa sync scripts. Decide the status first,
                # because the field writes below change todo.modified.
                mapped_status = resolve_status_for_terminal_todo(todo, google_task, mapped_status)
                if not is_erp_origin_todo(todo):
                    todo.db_set("description", task_description)
                    todo.db_set("custom_google_task_title", task_title)
                    todo.db_set("date", due_date)
                    todo.db_set("allocated_to", allocated_to)

                # If status doesnot match
                if mapped_status != todo.status:
                    # If ToDo has any reference then it shouldn't be closed by Google Task
                    if todo.reference_type and google_task.get("status") == "completed" and todo.status not in ["Closed", "Cancelled"]:
                        service = get_google_task_service(allocated_to)
                        payload = {
                            **google_task,
                            "title": f"[Hey!! You cant do that, Close the task in ERPNext] - {task_title}",
                            "status": "needsAction"
                        }
                        service.tasks().update(tasklist="@default",task=google_task_id, body=payload).execute()
                    else:
                        todo.db_set("status", mapped_status)
            else:
                # A deleted or hidden Google Task has nothing to bring into ERP
                if google_task.get("deleted") or google_task.get("hidden"):
                    continue
                # If ToDo doesn't exist, create a new ToDo with google task details
                new_todo = frappe.get_doc({
                    "doctype": "ToDo",
                    "description": task_description,
                    "date": due_date,
                    "status": mapped_status,
                    "custom_google_task_title": task_title,
                    "custom_google_task_id": google_task_id,
                    "allocated_to": allocated_to,
                    "custom_source": "Google Task"
                })
                new_todo.insert(ignore_permissions=True)

        except Exception as e:
            frappe.log_error(message = str(e),title = f"Failed to sync Google task {google_task_id} to ERP ToDo")

@frappe.whitelist()
def send_email_on_todo_created(doc, method):
    # Only send notifications for Action-type ToDos; Processa handles Process tasks
    if getattr(doc, "type", "") and doc.type != "Action":
        return
    if not doc.notify_allocated_to_via_email:
        return
    user_id = frappe.session.user
    user_email = frappe.db.get_value("User", user_id, "email")
    if user_email == doc.allocated_to:
        return
    recipients = [doc.allocated_to]
    todo_reference = ""
    todo_doc_type = ""
    todo_reference_link = ""
    if doc.reference_type and doc.reference_name:
        todo_reference = get_url_to_form("Todo", doc.name)
        todo_doc_type = doc.reference_type
        todo_reference_link = get_url_to_todo_reference_doc(todo_doc_type, doc.reference_name)
    args = frappe._dict({
                    "task_id": doc.custom_google_task_id,
                    "source": doc.custom_source,
                    "task_title": doc.custom_google_task_title,
                    "name":doc.name,
                    "todo_reference": todo_reference,
                    "todo_doc_type":todo_doc_type,
                    "description":doc.description,
                    "reference_name":doc.reference_name,
                    "todo_reference_link":todo_reference_link,
                    "due_date":doc.date,
                    "status" : doc.status,
                })

    message = frappe.render_template("one_fm/templates/emails/email_notification_on_task_creation.html", args)
    subject = f"""A Task has been Created via {doc.custom_source} by {user_id}"""
    sendemail(recipients= recipients, message=message, subject=subject)

def get_url_to_todo_reference_doc(document_type, name):
    url = ""
    if not document_type or not name:
        return ""
    try:
        if document_type == "HD Ticket":
            url = frappe.utils.get_url(f"/helpdesk/tickets/{name}")
        else:
            url = get_url_to_form(document_type, name)
        return url
    except Exception as e:
        frappe.log_error(message=str(e), title=f"Failed to get URL for {document_type} {name}")
        return ""