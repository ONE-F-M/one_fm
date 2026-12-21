import frappe
from frappe import _
from frappe.utils import flt

from hrms.hr.doctype.appraisal.appraisal import Appraisal

from one_fm.one_fm import processa_rules

GOAL_SCORE_SCRIPT = "Appraisal - Calculate Goal Score"


class AppraisalOverride(Appraisal):
    def set_goal_score(self, update=False):
        # The KRA goal completion formula lives in the Server Script, so the owner edits it there only.
        rules = processa_rules.site_rules(GOAL_SCORE_SCRIPT)
        if rules is None:
            frappe.throw(_("Server Script Appraisal - Calculate Goal Score is missing. Import the Appraisal Lifecycle."))

        for kra in self.appraisal_kra:
            # update progress for all goals as KRA linked could be removed or changed
            avg_goal_completion = rules["kra_goal_completion"](self.employee, self.appraisal_cycle, kra.kra)

            kra.goal_completion = flt(avg_goal_completion, kra.precision("goal_completion"))
            kra.goal_score = flt(kra.goal_completion * kra.per_weightage / 100, kra.precision("goal_score"))

            if update:
                kra.db_update()

        self.calculate_total_score()

        if update:
            self.calculate_final_score()
            self.db_update()

        return self
