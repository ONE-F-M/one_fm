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

def get_google_task_service(employee_email):
    """Return Google Tasks API service for the given employee email. Logs and returns None on error."""

    if not is_user_id_company_prefred_email_in_employee(employee_email):
        frappe.log_error(
            message="Employee {0} does not have a Google account associated.".format(employee_email), 
            title="Google Task Service Error - Employee Email: {0}".format(employee_email)
        )
        return None

    # Key from ONEFM General Setting > Google > Service Account JSON, falling
    # back to private/files/gcp.json for sites still carrying the file.
    from one_fm.one_fm.google_credentials import get_service

    try:
        return get_service(
            "tasks", "v1", ["https://www.googleapis.com/auth/tasks"], subject=employee_email
        )
    except Exception as e:
        frappe.log_error(title="Error reading Google credentials", message=str(e))
        return None

def queue_google_task_retry(todo, action, error):
    """WI-004500: keep a Google Tasks action that failed because Google was unavailable, for a later retry.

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
    """WI-004989: a ToDo made in ERP (it has a reference, or its source is not Google Task) owns its own fields."""
    return bool(todo.reference_type) or todo.custom_source != "Google Task"


def resolve_status_for_terminal_todo(todo, google_task, mapped_status):
    """WI-004989: the status the sync may give a ToDo, read before anything is written to it.

    A Closed or Cancelled ToDo keeps its status when its Google Task was deleted, or was not
    changed after the ToDo (Google "updated" is UTC, ToDo "modified" is system time).
    """
    if todo.status not in ("Closed", "Cancelled"):
        return mapped_status
    if google_task.get("deleted"):
        return todo.status
    google_updated = convert_utc_to_system_timezone(
        datetime.fromisoformat(google_task["updated"].replace("Z", "+00:00"))
    ).replace(tzinfo=None)
    if google_updated <= get_datetime(todo.modified):
        return todo.status
    return mapped_status


@frappe.whitelist(methods=["POST"])
def sync_google_tasks_with_todos():
    # WI-004989: the ONEFM General Setting button; it syncs every user, so only a System Manager may run it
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
    # WI-004989: not whitelisted; it runs only as the background job queued above, or from a patch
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
                # If ToDo already exists
                todo = frappe.get_doc("ToDo", todos[0]["name"])
                # WI-004989: same rules as the Processa sync scripts. Decide the status first,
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