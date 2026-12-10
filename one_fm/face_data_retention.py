"""Asks the face recognition service to delete a worker's face data once the worker has left."""
import frappe
import requests


def enqueue_on_left(doc, method=None):
	"""Employee on_update: queue the delete when the status turns Left on an enrolled worker."""
	if doc.has_value_changed("status") and doc.status == "Left" and doc.enrolled and doc.user_id:
		frappe.enqueue(delete_face_data, queue="short", employee=doc.name, enqueue_after_commit=True)


def retry_pending():
	"""Daily: send the delete again for every Left worker still marked enrolled."""
	for employee in frappe.get_all("Employee", filters={"status": "Left", "enrolled": 1, "user_id": ["is", "set"]}, pluck="name"):
		delete_face_data(employee)


def delete_face_data(employee: str) -> None:
	"""Clears enrolled on success; on failure logs the error and leaves enrolled set so retry_pending tries again."""
	user_id = frappe.db.get_value("Employee", employee, "user_id")
	try:
		result = requests.post(
			frappe.conf.face_recognition_service_base_url + "delete-user-data",
			json={"username": user_id},
			headers={"Authorization": f"Bearer {frappe.conf.face_recognition_service_token}"},
			timeout=10,
		)
		result.raise_for_status()
		if result.json().get("error"):
			raise ValueError(result.json().get("message"))
	except Exception:
		frappe.log_error(title=f"Face data delete failed | {employee}", message=frappe.get_traceback())
		return
	frappe.db.set_value("Employee", employee, "enrolled", 0)
