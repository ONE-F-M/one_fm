import frappe
from frappe import _
from frappe.utils import get_url, flt
from erpnext.quality_management.doctype.quality_feedback.quality_feedback import QualityFeedback
from one_fm.one_fm import processa_rules
from one_fm.one_fm.doctype.magic_link.magic_link import create_magic_link, get_encrypted_magic_link

CALCULATE_SCORE_SCRIPT = "Quality Feedback - Calculate Score"


class QualityFeedbackOverride(QualityFeedback):
    """
    Custom override for Frappe Quality Feedback DocType.
    """
    def on_update(self):
        # ERPNext's QualityFeedback defines no on_update; call it only when a parent does.
        parent_on_update = getattr(super(), "on_update", None)
        if parent_on_update:
            parent_on_update()

        # The score is calculated by the Server Script, so the owner edits it there only.
        rules = processa_rules.site_rules(CALCULATE_SCORE_SCRIPT)
        if rules is None:
            frappe.throw(_("Server Script Quality Feedback - Calculate Score is missing. Import the Quality Feedback Lifecycle."))

        quality_score_percentage = rules["quality_score"](self)
        current_score = getattr(self, "custom_quality_score_percentage", None) or 0
        if abs(flt(current_score) - flt(quality_score_percentage)) > 0.01:  # Only update if difference > 0.01
            self.db_set("custom_quality_score_percentage", quality_score_percentage)

    @frappe.whitelist()
    def set_parameters(self):
        """
        Set the parameters for the quality feedback.
        """
        if self.template and not getattr(self, "parameters", []):
            template_parameters = frappe.get_doc("Quality Feedback Template", self.template).parameters
            
            for parameter in template_parameters:
                self.append("parameters", {
                    "parameter": parameter.parameter,
                    "custom_rating_scale_name": parameter.custom_rating_scale
                })

@frappe.whitelist()
def get_quality_feedback_magic_link_url(quality_feedback: str) -> str | None:
    """
    Create magic link url for the quality feedback.
    """
    frappe.has_permission("Quality Feedback", "write", quality_feedback, throw=True)

    # Create a magic link for the quality feedback
    magic_link = create_magic_link("Quality Feedback", quality_feedback, "Quality Feedback")

    if magic_link:
        return get_url("/quality_feedback?magic_link=") + get_encrypted_magic_link(magic_link)

    return None
