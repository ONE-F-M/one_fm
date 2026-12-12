def get_medical_appointment_client_scripts():
	return [
		{
			"name": "Upload Medical Appointment Validation",
			"dt": "Medical Appointment",
			"view": "Form",
			"enabled": 1,
			"script": "frappe.ui.form.on(\"Medical Appointment\", {\r\n    before_workflow_action(frm) {\r\n        if (frm.doc.workflow_state === \"Draft\" && !frm.doc.upload_appointment_form) {\r\n            frappe.throw(__(\"Please upload the Appointment Form before submitting to the supervisor.\"));\r\n        }\r\n    }\r\n});",
		},
	]
