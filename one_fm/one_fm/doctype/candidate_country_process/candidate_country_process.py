# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.model.document import Document

from one_fm.one_fm import processa_rules

class CandidateCountryProcess(Document):
    def validate(self):
        ccp_rules()["complete_job_offer_row"](self)

        today = frappe.utils.getdate()
        rows = self.agency_process_details

        # ── 1. PLANNED DATE: static baseline set once at creation ─────────────
        # Uses dependency graph (before_task) to compute planned dates.
        self._compute_planned_dates(rows)

        # ── 2. LIVE PLAN DATE: dynamic cascade using dependency graph ─────────
        self._compute_live_plan_dates(rows)

        # ── 3. ETA STATUS: planned date vs actual / today ─────────────────────
        for row in rows:
            if row.get("status") == "Skipped":
                row.eta_status = ""
                continue

            planned = frappe.utils.getdate(row.get("planned_date")) if row.get("planned_date") else None
            actual  = frappe.utils.getdate(row.actual_date) if row.actual_date else None

            if not actual:
                if planned and today > planned:
                    row.eta_status = "Late"
                else:
                    row.eta_status = "Still Within Time frame"
            else:
                if planned and actual > planned:
                    row.eta_status = "Late"
                elif planned and actual < planned:
                    row.eta_status = "Completed Early"
                else:
                    row.eta_status = "Completed on time"

        # ── 4. Mirror ETAs to header fields ────────────────────────────────────
        if self.start_date:
            total_duration = 0
            if self.agency_country_process:
                total_duration = frappe.db.get_value("Agency Country Process", self.agency_country_process, "total_duration") or 0

            if total_duration:
                self.planned_eta = frappe.utils.add_days(self.start_date, int(total_duration))
            elif rows:
                planned_dates = [row.planned_date for row in rows if row.planned_date]
                if planned_dates:
                    self.planned_eta = max(planned_dates)
        elif rows:
            planned_dates = [row.planned_date for row in rows if row.planned_date]
            if planned_dates:
                self.planned_eta = max(planned_dates)

        if rows:
            live_dates = [row.live_plan_date for row in rows if row.live_plan_date]
            if live_dates:
                self.live_plan_eta = max(live_dates)
            elif self.planned_eta:
                self.live_plan_eta = self.planned_eta

    def _compute_planned_dates(self, rows):
        """
        Compute planned_date for each row based on the dependency graph.
        Only fills in rows that don't yet have a planned_date (static baseline,
        set once at creation and never overwritten by later recalculations).
        """
        if not self.start_date:
            return

        start = frappe.utils.getdate(self.start_date)
        row_map = {r.process_name: r for r in rows}
        memo = {}
        visiting = set()

        def get_planned_date(row):
            if row.process_name in memo:
                return memo[row.process_name]

            if row.get("planned_date"):
                planned = frappe.utils.getdate(row.planned_date)
                memo[row.process_name] = planned
                return planned

            if row.process_name in visiting:
                # Cycle detected
                return start
            visiting.add(row.process_name)

            if row.duration_in_days is None:
                visiting.remove(row.process_name)
                return None

            before_tasks = self._expand_through_skipped(self._parse_task_list(row.get("before_task")), row_map)
            if not before_tasks:
                planned = frappe.utils.add_days(start, row.duration_in_days)
                memo[row.process_name] = planned
                visiting.remove(row.process_name)
                return planned

            max_dep_date = None
            for dep_name in before_tasks:
                dep_row = row_map.get(dep_name)
                if not dep_row:
                    continue
                dep_date = get_planned_date(dep_row)
                if dep_date and (max_dep_date is None or dep_date > max_dep_date):
                    max_dep_date = dep_date

            anchor = max_dep_date or start
            planned = frappe.utils.add_days(anchor, row.duration_in_days)
            memo[row.process_name] = planned
            visiting.remove(row.process_name)
            return planned

        for row in rows:
            row.planned_date = get_planned_date(row)

    def _compute_live_plan_dates(self, rows):
        """
        Compute live_plan_date for each row based on actual completion
        dates of dependencies (falls back to live_plan_date, then planned_date).
        """
        if not self.start_date:
            return

        start = frappe.utils.getdate(self.start_date)
        row_map = {r.process_name: r for r in rows}
        memo = {}
        visiting = set()

        def get_live_date(row):
            if row.process_name in memo:
                return memo[row.process_name]
            if row.process_name in visiting:
                # Cycle detected
                return start
            visiting.add(row.process_name)

            if row.get("status") == "Skipped":
                memo[row.process_name] = None
                visiting.remove(row.process_name)
                return None

            if row.duration_in_days is None:
                visiting.remove(row.process_name)
                return None

            if row.actual_date:
                actual = frappe.utils.getdate(row.actual_date)
                memo[row.process_name] = actual
                visiting.remove(row.process_name)
                return actual

            before_tasks = self._expand_through_skipped(self._parse_task_list(row.get("before_task")), row_map)
            if not before_tasks:
                live = frappe.utils.add_days(start, row.duration_in_days)
                memo[row.process_name] = live
                visiting.remove(row.process_name)
                return live

            max_dep_date = None
            for dep_name in before_tasks:
                dep_row = row_map.get(dep_name)
                if not dep_row:
                    continue

                dep_date = None
                if dep_row.actual_date:
                    dep_date = frappe.utils.getdate(dep_row.actual_date)
                else:
                    dep_date = get_live_date(dep_row)

                if not dep_date and dep_row.planned_date:
                    dep_date = frappe.utils.getdate(dep_row.planned_date)

                if dep_date and (max_dep_date is None or dep_date > max_dep_date):
                    max_dep_date = dep_date

            anchor = max_dep_date or start
            live = frappe.utils.add_days(anchor, row.duration_in_days)
            memo[row.process_name] = live
            visiting.remove(row.process_name)
            return live

        for row in rows:
            row.live_plan_date = get_live_date(row)

    @staticmethod
    def _parse_task_list(task_str):
        """Parse a comma-separated task list into a list of stripped task names."""
        if not task_str:
            return []
        return [t.strip() for t in task_str.split(",") if t.strip()]

    def _expand_through_skipped(self, task_names, row_map, _seen=None):
        """
        Replace any Skipped process name in task_names with its own before_task
        names (recursively), so date computation anchors off the nearest
        non-skipped ancestor instead of stopping at a skipped step.
        """
        if _seen is None:
            _seen = set()
        resolved = []
        for name in task_names:
            if name in _seen:
                continue
            dep_row = row_map.get(name)
            if dep_row and dep_row.get("status") == "Skipped":
                _seen.add(name)
                skip_before = self._parse_task_list(dep_row.get("before_task"))
                resolved.extend(self._expand_through_skipped(skip_before, row_map, _seen))
            else:
                resolved.append(name)
        return resolved

    def autoname(self):
        if not self.candidate_name and self.job_applicant:
            self.candidate_name = frappe.db.get_value('Job Applicant', self.job_applicant, 'applicant_name')

        if self.candidate_name and self.job_offer:
            self.name = f"{self.candidate_name} - {self.job_offer}"
        elif self.candidate_name:
            self.name = self.candidate_name
        else:
            from frappe.model.naming import make_autoname
            self.name = make_autoname('CCP-#####')

    def after_insert(self):
        if self.agency_process_details:
            for agency_process_details in self.agency_process_details:
                if agency_process_details.reference_type:
                    self.current_process_id = agency_process_details.name
                    self.db_set('current_process_id', agency_process_details.name)
                    break

    def on_update(self):
        """Auto-create linked DocType records when a step reaches its trigger status."""
        if getattr(self.flags, '_in_auto_create', False):
            return
        self.flags._in_auto_create = True
        try:
            self._auto_create_next_records()
        finally:
            self.flags._in_auto_create = False

    def _auto_create_next_records(self):
        """
        Data-driven trigger logic using before_task dependencies.

        When a task's status matches its reference_complete_status_value,
        find all tasks whose before_task includes this task and auto-create
        their linked records — but only if ALL of their before_task
        dependencies are also complete.
        """
        rows = self.agency_process_details
        if not rows:
            return

        row_map = {r.process_name: r for r in rows}

        for row in rows:
            # A row hands off to its dependents either by reaching its configured
            # completion status, or by being Skipped (nothing to wait for).
            is_skipped = row.status == "Skipped"
            is_complete = bool(row.reference_complete_status_value) and row.status == row.reference_complete_status_value
            if not (is_skipped or is_complete):
                continue

            # This task is complete (or skipped) — find tasks that depend on it (by before_task)
            dependent_rows = [
                r for r in rows
                if row.process_name in self._parse_task_list(r.get("before_task"))
            ]
            for target_row in dependent_rows:
                if not target_row.reference_type:
                    continue

                # Skip if record already exists
                if target_row.reference_name:
                    continue

                # Check ALL before_task dependencies of the target are complete
                if not self._all_dependencies_met(target_row, row_map):
                    continue

                new_doc = self._create_linked_record(target_row)
                if new_doc:
                    target_row.reference_name = new_doc.name
                    target_row.db_set("reference_name", new_doc.name, update_modified=False)

    def _all_dependencies_met(self, target_row, row_map):
        """
        Check if ALL before_task dependencies of target_row are complete.
        A dependency is "met" when its status matches its reference_complete_status_value,
        or it is Skipped.
        """
        before_tasks = self._parse_task_list(target_row.get("before_task"))
        if not before_tasks:
            return True  # No dependencies — always ready

        for dep_name in before_tasks:
            dep_row = row_map.get(dep_name)
            if not dep_row:
                return False  # Missing dependency row — treat as not met

            # Skipped counts as met
            if dep_row.get("status") == "Skipped":
                continue

            # Check if the dependency has reached its completion status
            if dep_row.reference_complete_status_value:
                if dep_row.status != dep_row.reference_complete_status_value:
                    return False  # This dependency is not yet complete
            else:
                # No completion status configured — check if it has an actual_date
                if not dep_row.actual_date:
                    return False

        return True

    def _create_linked_record(self, row):
        """Create a new record of the linked DocType for this process step."""
        doctype = row.reference_type
        if not doctype:
            return None

        meta = frappe.get_meta(doctype)

        # Skip DocTypes that don't have candidate_country_process link
        if not meta.has_field("candidate_country_process"):
            return None

        # Build the new document with candidate_country_process link
        try:
            new_doc = frappe.new_doc(doctype)
            new_doc.candidate_country_process = self.name

            # Map common fields if they exist on the target DocType
            field_map = {
                "candidate_name": self.candidate_name,
                "passport_number": self.passport_number,
            }
            for field, value in field_map.items():
                if meta.has_field(field) and value:
                    new_doc.set(field, value)

            new_doc.flags.ignore_mandatory = True
            new_doc.insert()

            frappe.msgprint(
                f"Auto-created {doctype}: <b>{new_doc.name}</b>",
                indicator="green",
                alert=True,
            )
            return new_doc

        except Exception as e:
            frappe.log_error(
                title="CCP Auto-Create Error",
                message=f"Failed to auto-create {doctype} for {self.name}: {e}",
            )
            return None

    @frappe.whitelist()
    def get_workflow(self):
        workflow_list = []
        if self.agency_process_details:
            for workflow in self.agency_process_details:
                if workflow.reference_type and workflow.name == self.current_process_id:
                    if workflow.reference_name:
                        workflow_list.append(frappe.get_doc(workflow.reference_type, workflow.reference_name).as_dict())
                    else:
                        workflow_list.append({"new_doc": True, "doctype": workflow.reference_type})
        return workflow_list

    @frappe.whitelist()
    def sync_with_template(self):
        """
        Synchronize the child table rows with the current Agency Country Process template.
        - Adds missing steps.
        - Updates duration_in_days, sequence_type, before_task, after_task, responsible,
          attachment_required, notes_required, reference_type, and status options.
        - Preserves existing reference_name, actual_date, and completion status.
        - Recalculates dates and saves.
        """
        if not self.agency_country_process:
            frappe.throw(frappe._("Please select an Agency Country Process template first."))

        acp_doc = frappe.get_doc('Agency Country Process', self.agency_country_process)
        existing_rows = {row.process_name: row for row in self.agency_process_details}

        # List to hold the synchronized rows in correct template order
        new_details = []

        for template_row in acp_doc.agency_process_details:
            if template_row.process_name in existing_rows:
                # Update existing row settings from template
                row = existing_rows[template_row.process_name]
                row.responsible = template_row.responsible
                row.duration_in_days = template_row.duration_in_days
                row.parallel_group = frappe.utils.cint(template_row.get("parallel_group") or 0)
                row.sequence_type = template_row.sequence_type or "Sequential"
                row.before_task = template_row.before_task or ""
                row.after_task = template_row.after_task or ""
                row.attachment_required = template_row.attachment_required
                row.notes_required = template_row.notes_required
                row.reference_type = template_row.reference_type
                row.reference_complete_status_field = template_row.reference_complete_status_field
                row.reference_complete_status_value = template_row.reference_complete_status_value
                new_details.append(row)
            else:
                # Add new row from template
                row = self.append("agency_process_details", {})
                row.process_name = template_row.process_name
                row.responsible = template_row.responsible
                row.duration_in_days = template_row.duration_in_days
                row.parallel_group = frappe.utils.cint(template_row.get("parallel_group") or 0)
                row.sequence_type = template_row.sequence_type or "Sequential"
                row.before_task = template_row.before_task or ""
                row.after_task = template_row.after_task or ""
                row.attachment_required = template_row.attachment_required
                row.notes_required = template_row.notes_required
                row.reference_type = template_row.reference_type
                row.reference_complete_status_field = template_row.reference_complete_status_field
                row.reference_complete_status_value = template_row.reference_complete_status_value
                row.status = "Pending"
                new_details.append(row)

        # Retain any rows that are NOT in the template but have progress/records linked (to protect data)
        for name, row in existing_rows.items():
            if name not in [t.process_name for t in acp_doc.agency_process_details]:
                if row.reference_name or row.status != "Pending":
                    new_details.append(row)

        # Re-assign child table in correct order and save
        self.agency_process_details = new_details
        for idx, row in enumerate(self.agency_process_details, start=1):
            row.idx = idx
        self.flags.ignore_mandatory = True
        self.save()
        frappe.msgprint(
            frappe._("Successfully synchronized tracker steps with the latest template changes!"),
            indicator="green",
            alert=True,
        )


def recalculate_ccp_live_eta(ccp_name: str):
    """Recalculate live ETA by loading and saving the CCP document.
    This triggers validate() which cascades all planned_date and live_plan_date calculations
    correctly via the dependency graph.
    """
    if not ccp_name:
        return
    if getattr(frappe.local, "in_ccp_recalculation", False):
        return
    frappe.local.in_ccp_recalculation = True
    try:
        doc = frappe.get_doc("Candidate Country Process", ccp_name)
        doc.save()
    except Exception as e:
        frappe.log_error(title="CCP Recalculate Error", message=f"Failed to recalculate CCP live ETA for {ccp_name}: {e}")
    finally:
        frappe.local.in_ccp_recalculation = False


def ccp_rules():
    """The functions of the "CCP - Rules" Server Script. Throws when the script is missing."""
    rules = processa_rules.site_rules("CCP - Rules")
    if rules is None:
        frappe.throw(_("Server Script CCP - Rules is missing. Import the Candidate Country Process rules."))
    return rules
