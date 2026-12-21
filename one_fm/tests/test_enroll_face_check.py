"""Enrolment calls the face service only when the site endpoint and the employee's own face recognition are both on."""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from one_fm.api.v1.face_recognition import enroll
from one_fm.tests.test_store_reviewer_shifts import _make_employee

MODULE = "one_fm.api.v1.face_recognition"


class TestEnrollFaceCheck(FrappeTestCase):
	def setUp(self):
		self.employee = _make_employee()
		self.employee_id = f"ENR-{frappe.generate_hash(length=6)}"
		frappe.db.set_value("Employee", self.employee, "employee_id", self.employee_id)
		frappe.db.set_single_value("ONEFM General Setting", "enable_face_recognition_endpoint", 1)
		frappe.local.response = frappe._dict()

	def tearDown(self):
		frappe.db.rollback()

	def _enroll(self, face_recognition_on):
		frappe.db.set_value("Employee", self.employee, "custom_enable_face_recognition", face_recognition_on)
		with patch(f"{MODULE}.check_own_employee", return_value=True), patch(
			f"{MODULE}.verify_via_face_recogniton_service", return_value=(True, "Successful")
		) as service, patch(f"{MODULE}.update_onboarding_employee"), patch(
			f"{MODULE}.face_recog_base_url", "http://face.test/"
		), patch.object(frappe.db, "commit"), patch.object(frappe, "request", SimpleNamespace(files={})):
			enroll(employee_id=self.employee_id, video="video-bytes", video_mime="video/mp4")
		return service

	def test_enrolment_skips_the_face_service_when_the_employee_has_it_off(self):
		service = self._enroll(0)

		service.assert_not_called()
		self.assertEqual(frappe.local.response.status_code, 201, frappe.local.response.get("error"))
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "enrolled"), 1)

	def test_enrolment_calls_the_face_service_when_the_employee_has_it_on(self):
		service = self._enroll(1)

		service.assert_called_once()
		self.assertEqual(frappe.local.response.status_code, 201, frappe.local.response.get("error"))
