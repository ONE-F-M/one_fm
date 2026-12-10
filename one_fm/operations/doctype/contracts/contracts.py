# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt

# days_off was hidden because it reset to 0 on save for no reason
from __future__ import unicode_literals
import frappe, json
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta
import calendar
from frappe.model.document import Document
from collections import deque

from frappe.utils import (
    cstr,month_diff,today,getdate,date_diff,add_years, cint, add_to_date, get_first_day,
    get_last_day, get_datetime, flt, add_days,add_months,get_date_str, now
)
from frappe import _
from one_fm.processor import sendemail
from one_fm.utils import get_field_with_label


class ContractDeactivationBlocked(frappe.ValidationError):
    pass


# Parent-first order: reactivation must switch parents on before children.
CASCADE_DOCTYPES = ("Operations Site", "Operations Shift", "Operations Role", "Operations Post")


def contract_rules(script_name):
    """The functions of a Contracts process Server Script; throws when the script is missing."""
    from one_fm.one_fm.processa_rules import site_rules

    rules = site_rules(script_name)
    if rules is None:
        frappe.throw(_("Import the Contract Creation Lifecycle process configuration and try again."))
    return rules


class Contracts(Document):
    def validate(self):
        self.calculate_contract_duration()
        self.sync_contract_item_operations()
        errors = contract_rules("Contract Lifecycle - Validate Contract Data")["contract_errors"](self)
        if errors:
            frappe.throw("<br>".join(errors))
        contract_rules("Contract Lifecycle - Calculate Contract Dates")["calculate_contract_dates"](self)

    def check_no_active_employees(self):
        """Block inactivation while another Active contract shares the project or
        Active employees are still on its Sites/Shifts."""
        other_contract = frappe.db.exists(
            "Contracts",
            {"project": self.project, "workflow_state": "Active", "name": ["!=", self.name]},
        )
        if other_contract:
            frappe.throw(
                _("Contract {0} cannot be set to Inactive: Project {1} is also used by the Active contract {2}.").format(
                    self.name, self.project, other_contract
                ),
                exc=ContractDeactivationBlocked,
            )

        Employee = frappe.qb.DocType("Employee")
        Site = frappe.qb.DocType("Operations Site")
        Shift = frappe.qb.DocType("Operations Shift")
        employees = (
            frappe.qb.from_(Employee)
            .select(Employee.name, Employee.employee_name)
            .where(Employee.status == "Active")
            .where(
                Employee.site.isin(frappe.qb.from_(Site).select(Site.name).where(Site.project == self.project))
                | Employee.shift.isin(frappe.qb.from_(Shift).select(Shift.name).where(Shift.project == self.project))
            )
        ).run(as_dict=True)
        if employees:
            msg = _("Contract {0} cannot be set to Inactive: {1} Active employee(s) are still on its Sites or Shifts. Reassign or off-board them first:").format(
                self.name, len(employees)
            )
            for employee in employees:
                msg += "<br/><a href='/app/employee/{0}'>{0}: {1}</a>".format(employee.name, employee.employee_name)
            frappe.throw(msg, exc=ContractDeactivationBlocked)

    def deactivate_operations(self):
        """Guard, then switch off the project's Open Project and Active Sites/Shifts/Roles/Posts,
        recording each one so reactivation restores exactly these."""
        self.check_no_active_employees()

        project = frappe.db.get_value("Project", self.project, ["status", "percent_complete_method"], as_dict=True)
        if project and project.status == "Open":
            self.add_deactivated_record("Project", self.project, json.dumps(project))
            # Manual stops task progress from flipping the status back to Open.
            frappe.db.set_value("Project", self.project, {"status": "Completed", "percent_complete_method": "Manual"})

        for doctype in CASCADE_DOCTYPES:
            table = frappe.qb.DocType(doctype)
            fields = [table.name]
            if doctype == "Operations Post":
                fields += [table.start_date, table.end_date]
            rows = (
                frappe.qb.from_(table).select(*fields)
                .where(table.project == self.project).where(table.status == "Active")
            ).run(as_dict=True)
            if not rows:
                continue
            for row in rows:
                previous = None
                if doctype == "Operations Post":
                    previous = json.dumps({"start_date": cstr(row.start_date), "end_date": cstr(row.end_date)})
                self.add_deactivated_record(doctype, row.name, previous)
            frappe.qb.update(table).set(table.status, "Inactive").where(
                table.name.isin([row.name for row in rows])
            ).run()

        frappe.enqueue(
            "one_fm.operations.doctype.contracts.contracts.purge_future_schedules",
            queue="long",
            timeout=3600,
            enqueue_after_commit=True,
            job_id=f"contract-purge-{self.name}",
            deduplicate=True,
            contract=self.name,
        )

    def add_deactivated_record(self, doctype, name, previous_value=None):
        self.append("deactivated_records", {
            "reference_doctype": doctype,
            "reference_name": name,
            "previous_value": previous_value,
            "deactivated_on": today(),
        }).db_insert()

    def reactivate_operations(self):
        """Restore, top-down, only what deactivate_operations switched off and has not been restored."""
        pending = [d for d in self.deactivated_records if not d.restored_on]
        if not pending:
            return

        for d in pending:
            if d.reference_doctype == "Project":
                frappe.db.set_value("Project", d.reference_name, json.loads(d.previous_value))

        posts = []
        for doctype in CASCADE_DOCTYPES:
            names = [d.reference_name for d in pending if d.reference_doctype == doctype]
            if not names:
                continue
            table = frappe.qb.DocType(doctype)
            query = frappe.qb.update(table).set(table.status, "Active").where(table.name.isin(names))
            if doctype == "Operations Post":
                # Reset the window so the schedule builder fills the new contract period.
                query = query.set(table.start_date, max(getdate(), getdate(self.start_date))).set(table.end_date, self.end_date)
                posts = names
            query.run()

        Record = frappe.qb.DocType("Contract Deactivated Record")
        frappe.qb.update(Record).set(Record.restored_on, today()).where(
            Record.name.isin([d.name for d in pending])
        ).run()
        for d in pending:
            d.restored_on = today()

        if posts:
            frappe.enqueue(
                "one_fm.operations.doctype.contracts.contracts.rebuild_post_schedules",
                queue="long",
                timeout=3600,
                enqueue_after_commit=True,
                job_id=f"contract-rebuild-{self.name}",
                deduplicate=True,
                posts=posts,
            )

    def get_inactivation_recipients(self):
        """Operation Settings recipients plus this contract's notification members."""
        users = [d.user for d in frappe.get_single("Operation Settings").contract_inactivation_recipients]
        users += [d.user for d in self.notification_members]
        return list(dict.fromkeys(u for u in users if u and u != "Administrator"))

    def send_inactivation_email(self):
        """Send email notification when a contract is set to Inactive."""
        recipients = self.get_inactivation_recipients()

        if not recipients:
            frappe.log_error(
                message=_("No notification members configured for contract {0}. "
                          "Inactivation email was not sent.").format(self.name),
                title=_("Contract Inactivation Email Skipped")
            )
            return

        client_name = frappe.db.get_value("Customer", self.client, "customer_name") or self.client

        context = {
            "contract_id": self.name,
            "client_name": client_name,
            "end_date": frappe.utils.formatdate(self.end_date),
            "link": frappe.utils.get_url_to_form("Contracts", self.name),
            "switched_off": {},
        }
        for d in self.deactivated_records:
            if not d.restored_on:
                context["switched_off"].setdefault(d.reference_doctype, []).append(d.reference_name)

        msg = frappe.render_template(
            "one_fm/templates/emails/contract_inactivation.html",
            context=context
        )

        sendemail(
            recipients=recipients,
            subject=_("Contract Inactivation Notification — {0}").format(self.name),
            content=msg,
            reference_doctype="Contracts",
            reference_name=self.name,
        )

    def calculate_contract_duration(self):
        # A Draft may be saved with the dates left empty. Skip the calculation
        # in that case so we don't derive a misleading duration from
        # getdate(None) (which resolves to today).
        if not (self.start_date and self.end_date):
            self.duration = None
            self.duration_in_days = None
            return

        start_date = getdate(self.start_date)
        end_date = getdate(self.end_date)

        duration_in_days = date_diff(end_date, start_date) + 1
        self.duration_in_days = cstr(duration_in_days)

        diff = relativedelta(end_date + timedelta(days=1), start_date)

        parts = []
        if diff.years > 0:
            parts.append(f"{diff.years} {'year' if diff.years == 1 else 'years'}")

        if diff.months > 0:
            parts.append(f"{diff.months} {'month' if diff.months == 1 else 'months'}")

        if diff.days > 0:
            parts.append(f"{diff.days} {'day' if diff.days == 1 else 'days'}")

        if len(parts) > 1:
            self.duration = ", ".join(parts[:-1]) + " and " + parts[-1]
        elif parts:
            self.duration = parts[0]
        else:
            self.duration = "0 days"

    @frappe.whitelist()
    def generate_sales_invoice(self, month: str | int, year: str | int, attendance_based_on: str = "Attendance Status"):
        """
        Generate a Sales Invoice for this contract for a specific month and year.

        Args:
            month (int or str): The month (1-12) for which to generate the invoice.
            year (int or str): The year (e.g., 2024) for which to generate the invoice.

        Returns:
            Document: The created Sales Invoice document.

        Raises:
            frappe.ValidationError: If there is an error during invoice creation.

        This method creates and saves a new Sales Invoice in the database for the specified
        month and year, using the contract's client, project, and items. The invoice will
        include all relevant items for the contract and set the due date to one day after
        the current date.

        The billing rules live in the Server Script "Generate Due Contract Invoices" of the
        Contract Service Billing Scheduler process; this method only triggers them.
        """
        frappe.has_permission("Sales Invoice", "create", throw=True)

        from one_fm.one_fm.processa_rules import site_rules

        rules = site_rules("Generate Due Contract Invoices")
        if rules is None:
            frappe.throw(_(
                "The Server Script Generate Due Contract Invoices is missing, so the Sales Invoice cannot be generated. "
                "Import the Contract Service Billing Scheduler process configuration and try again."
            ))

        return rules["generate_sales_invoice"](self, month, year, attendance_based_on)


    @frappe.whitelist()
    def make_delivery_note(self):
        """
            Create delivery note from contracts
        """
        try:
            delivery_note_list = []
            dn_items = json.loads(frappe.form_dict.dn_items)['items']
            if(self.create_sales_invoice_as=="Single Invoice"):
                # create general Delivery Note
                items = []
                for i in dn_items:
                    i = frappe._dict(i)
                    if(i.rate):
                        items.append({'item_code':i.item_code, 'qty':i.qty,
                                'rate':i.rate, 'amount':i.rate*i.qty})
                    else:
                        items.append({'item_code':i.item_code,'qty':i.qty,})

                dn = frappe.get_doc({
                    'title': self.client + ' - ' + 'Single DN',
                    'doctype':'Delivery Note',
                    'customer':self.client,
                    'contracts':self.name,
                    'projects':self.project,
                    'set_warehouse':'WRH-1018-0003',
                    'delivery_based_on':'Monthly',
                    'items':items
                })
                if(self.price_list):
                    dn.selling_price_list = self.price_list
                dn.insert(ignore_permissions=True)
                # dn.run_method('validate')
                for i in dn.items:
                    i.amount = i.rate*i.qty
                dn.save()
                delivery_note_list.append(dn)
                return {'dn_name_list': [dn.name], 'delivery_note_list':delivery_note_list}

            elif(self.create_sales_invoice_as=='Separate Item Line for Each Site'):
                # create Item Line Delivery Note
                items = []
                for i in dn_items:
                    i = frappe._dict(i)
                    if(i.rate):
                        items.append({
                                'item_code':i.item_code, 'qty':i.qty,
                                'rate':i.rate, 'amount':i.rate*i.qty, 'site':i.site
                            })
                    else:
                        items.append({
                                'item_code':i.item_code, 'qty':i.qty, 'site':i.site
                            })

                dn = frappe.get_doc({
                    'title': self.client + ' - ' + 'Item Line',
                    'doctype':'Delivery Note',
                    'customer':self.client,
                    'contracts':self.name,
                    'projects':self.project,
                    'set_warehouse':'WRH-1018-0003',
                    'delivery_based_on':'Monthly',
                    'items':items
                })
                if(self.price_list):
                    dn.selling_price_list = self.price_list
                dn.insert(ignore_permissions=True)
                # dn.run_method('validate')
                for i in dn.items:
                    i.amount = i.rate*i.qty
                dn.save()
                delivery_note_list.append(dn)
                return {'dn_name_list': [dn.name], 'delivery_note_list':delivery_note_list}

            elif(self.create_sales_invoice_as=='Separate Invoice for Each Site'):
                # create Separate Delivery Note for each site

                sites_dict = {}
                # sort items baed on site
                for i in dn_items:
                    i = frappe._dict(i)
                    if(sites_dict.get(i.site)):
                        sites_dict.get(i.site).append(i)
                    else:
                        sites_dict[i.site] = [i]

                # prepare items

                for site, _items in sites_dict.items():
                    items = []
                    for i in _items:
                        if(i.rate):
                            items.append({
                            'item_code':i.item_code, 'qty':i.qty,
                            'rate':i.rate, 'amount':i.rate*i.qty, 'site':site
                            })
                        else:
                            items.append({
                                    'item_code':i.item_code, 'qty':i.qty, 'site':i.site
                                })

                    dn = frappe.get_doc({
                        'title': self.client + ' - ' + site,
                        'doctype':'Delivery Note',
                        'customer':self.client,
                        'contracts':self.name,
                        'projects':self.project,
                        'set_warehouse':'WRH-1018-0003',
                        'delivery_based_on':'Monthly',
                        'items':items
                    })
                    if(self.price_list):
                        dn.selling_price_list = self.price_list
                    dn.insert(ignore_permissions=True)
                    # dn.run_method('validate')
                    for i in dn.items:
                        i.amount = i.rate*i.qty
                    dn.save()
                    delivery_note_list.append(dn)
                return {'dn_name_list': [dn.name for dn in delivery_note_list], 'delivery_note_list':delivery_note_list}

        except Exception as e:
            frappe.throw(str(e))


    @frappe.whitelist()
    def get_contract_sites(self):
        # GET SITES FOR THE CONTRACT
        posting_date = datetime.today().date()
        first_day = frappe.utils.get_first_day(posting_date).day
        last_day = frappe.utils.get_last_day(posting_date).day

        query = frappe.db.sql(f"""
            SELECT site FROM `tabEmployee Schedule`
            WHERE project="{self.project}" AND
            date BETWEEN '{posting_date.replace(day=1)}' AND
            '{posting_date.replace(day=last_day)}'
            GROUP BY site
        ;""", as_dict=1)
        if query:
            return [i.site for i in query if i.site]
        else:
            frappe.throw(f"No contracts site for {self.project} between {posting_date.replace(day=1)} AND {posting_date.replace(day=last_day)}")


    def sync_contract_item_operations(self):
        """
        Auto-populate the Contract Items Operation table from the Contract Item table.
        Each row in the items table is mapped to a corresponding row in contract_items_operation
        by item_code. Existing rows in contract_items_operation are preserved/updated; new ones
        are appended, while obsolete ones are removed. Duplicate item_codes are also supported.
        """
        if not self.items:
            self.set('contract_items_operation', [])
            return

        # Create a pool of existing operations grouped by item_code
        existing_ops_pool = {}
        for row in (self.contract_items_operation or []):
            if row.item_code not in existing_ops_pool:
                existing_ops_pool[row.item_code] = deque()
            existing_ops_pool[row.item_code].append(row)

        new_ops = []

        for item in self.items:
            if not item.item_code:
                continue

            ops_row = None
            if item.item_code in existing_ops_pool and existing_ops_pool[item.item_code]:
                ops_row = existing_ops_pool[item.item_code].popleft()

            if ops_row:
                ops_row.count = item.count
                ops_row.rate_type = item.rate_type
                ops_row.item_type = item.item_type
                new_ops.append(ops_row)
            else:
                new_ops.append({
                    'item_code': item.item_code,
                    'count': item.count,
                    'rate_type': item.rate_type,
                    'item_type': item.item_type,
                })

        self.set('contract_items_operation', new_ops)

        # Re-index idx values so serial numbers are always sequential (1, 2, 3...)
        for i, row in enumerate(self.contract_items_operation, start=1):
            row.idx = i

def contracts_has_permission(doc, ptype, user):
    """Restrict write access to Contracts to users listed in Process Tasks.

    System Managers are always allowed. For write/create/delete operations,
    only users whose email matches a Process Task (erp_document='Contracts',
    process_name='Others') employee_user are permitted. Read access is not
    restricted by this hook.
    """
    if ptype == "read":
        return None  # Don't interfere with read permissions

    if "System Manager" in frappe.get_roles(user):
        return None  # System Manager always allowed — defer to default logic

    # Get all designated users from Contracts Process Tasks
    designated_users = frappe.get_all(
        "Process Task",
        filters={
            "erp_document": "Contracts",
            "process_name": "Others",
        },
        pluck="employee_user"
    )

    if user not in designated_users:
        return False  # Block write for non-designated users

    return None  # Allow Frappe's default permission logic for designated users


@frappe.whitelist()
def is_contracts_process_task_user() -> bool:
    """Check if the current user is a designated Contracts Process Task user.

    Returns True if the user is a System Manager or if their email matches
    an employee_user in a Process Task for Contracts.
    """
    if "System Manager" in frappe.get_roles():
        return True

    designated_users = frappe.get_all(
        "Process Task",
        filters={
            "erp_document": "Contracts",
            "process_name": "Others",
        },
        pluck="employee_user"
    )

    return frappe.session.user in designated_users


@frappe.whitelist()
def get_contracts_asset_items(contracts):
    contracts_item_list = frappe.db.sql("""
        SELECT ca.item_code, ca.count as qty, ca.uom
        FROM `tabContract Asset` ca , `tabContracts` c
        WHERE c.name = ca.parent and ca.parenttype = 'Contracts'
        and c.frequency = 'Monthly'
        and ca.docstatus = 0 and ca.parent = %s order by ca.idx asc
    """, (contracts), as_dict=1)
    return contracts_item_list

@frappe.whitelist()
def get_contracts_items(contracts):
    contracts_item_list = frappe.db.sql("""
        SELECT ca.item_code,ca.count as qty, uom, price_list_rate, days_off
        FROM `tabContract Item` ca , `tabContracts` c
        WHERE c.name = ca.parent and ca.parenttype = 'Contracts'
        and ca.docstatus = 0 and ca.parent = %s order by ca.idx asc
    """, (contracts), as_dict=1)
    return contracts_item_list

@frappe.whitelist()
def get_item_variant_attributes(item_code: str) -> dict:
    """Fetch Gender, Working Days, and Working Hours from Item Variant Attribute table."""
    attributes = frappe.get_all("Item Variant Attribute",
        filters={
            "parent": item_code,
            "attribute": ["in", ["Gender", "Working Days", "Working Hours"]]
        },
        fields=["attribute", "attribute_value"]
    )

    result = {
        "gender": None,
        "working_days": None,
        "working_hours": None
    }

    for attr in attributes:
        if attr.attribute == "Gender":
            result["gender"] = attr.attribute_value
        elif attr.attribute == "Working Days":
            result["working_days"] = attr.attribute_value
        elif attr.attribute == "Working Hours":
            result["working_hours"] = attr.attribute_value

    return result

@frappe.whitelist()
def insert_login_credential(url, user_name, password, client):
    password_management_name = client+'-'+user_name
    password_management = frappe.new_doc('Password Management')
    password_management.flags.ignore_permissions  = True
    password_management.update({
        'password_management':password_management_name,
        'password_category': 'Customer Portal',
        'url': url,
        'username':user_name,
        'password':password
    }).insert()

    frappe.msgprint(msg = 'Online portal credentials are saved into password management',
       title = 'Notification',
       indicator = 'green'
    )

    return 	password_management

#renew contracts by one year
def auto_renew_contracts():
    from one_fm.operations.doctype.operations_post.operations_post import create_new_schedule_for_project
    filters = {
        'end_date' : today(),
        'is_auto_renewal' : 1,
        'workflow_state': 'Active'
    }
    contracts_list = frappe.db.get_list('Contracts', fields="name", filters=filters, order_by="start_date")
    for contract in contracts_list:
        contract_doc = frappe.get_doc('Contracts', contract)
        contract_date = contract_doc.append('contract_date')
        contract_date.contract_start_date = contract_doc.start_date
        contract_date.contract_end_date = contract_doc.end_date
        duration = date_diff(contract_doc.end_date, contract_doc.start_date)
        contract_doc.start_date = add_days(contract_doc.end_date, 1)
        contract_doc.end_date = add_days(contract_doc.end_date, duration + 1)
        contract_doc.save()
        frappe.db.commit()
        create_new_schedule_for_project(contract_doc.project)

def get_service_items_invoice_amounts(contract, date, current_month=False):
    # use date args instead of system date
    first_day_of_month = cstr(get_first_day(date))
    last_day_of_month = cstr(get_last_day(date))

    temp_invoice_year = first_day_of_month.split("-")[0]
    temp_invoice_month = first_day_of_month.split("-")[1]

    if str(contract.due_date).lower() != "end of month":
        invoice_date = temp_invoice_year + "-" + temp_invoice_month + "-" + contract.due_date
    else:
        invoice_date = temp_invoice_year + "-" + temp_invoice_month + "-" + last_day_of_month.split("-")[2]

    project = contract.project
    contract_overtime_rate = contract.overtime_rate

    master_data = []

    for item in contract.items:
        item_group = str(item.subitem_group)

        if item_group.lower() == "service":
            uom = str(item.uom)

            if uom.lower() == "hourly":
                data = get_item_hourly_amount(item, project, first_day_of_month, last_day_of_month, invoice_date, contract_overtime_rate, current_month)
                master_data.append(data)

            elif uom.lower() == "daily":
                data = get_item_daily_amount(item, project, first_day_of_month, last_day_of_month, invoice_date, contract_overtime_rate, current_month)
                master_data.append(data)

            elif item.rate_type == "Monthly":
                data = get_item_monthly_amount(item, contract, first_day_of_month, last_day_of_month, invoice_date, current_month)
                master_data.append(data)

    return master_data

def get_item_hourly_amount(item, project, first_day_of_month, last_day_of_month, invoice_date, contract_overtime_rate, current_month=False, site=None):
    """ This method computes the total number of hours worked by employees for a particular service item by referring to
        the attendance for days prior to invoice due date and employee schedules ahead of the invoice due date,
        hence calculating the amount for the service amount.

    Args:
        item: item object
        project: project linked with contract
        first_day_of_month: date of first day of the month
        last_day_of_month: date of last day of the month
        invoice_date: date of invoice due
        contract_overtime_rate: hourly overtime rate specified for the contract

    Returns:
        dict: item amount and item data
    """
    item_code = item.item_code

    days_in_month = int(last_day_of_month.split("-")[2])

    item_price = item.item_price
    item_rate = item.rate
    days_off = frappe.get_value("Item Price", item_price, ["days_off"])
    shift_hours = item.shift_hours
    working_days_in_month = days_in_month - (int(days_off) * 4)

    item_hours = 0
    expected_item_hours = working_days_in_month * shift_hours * cint(item.count)
    amount = 0

    # Get post types with sale item as item code
    operations_role_list = frappe.db.get_list("Operations Role", pluck='name', filters={'sale_item': item_code}) # ==> list of post type names : ['post type A', 'post type B', ...]

    attendance_filters = {}
    if current_month:
        attendance_filters.update({'attendance_date': ['between', (first_day_of_month, add_to_date(invoice_date, days=-1))]})
    else:
        attendance_filters.update({'attendance_date': ['between', (first_day_of_month, last_day_of_month)]})

    attendance_filters.update({'operations_role': ['in', operations_role_list]})
    attendance_filters.update({'project': project})
    attendance_filters.update({'status': "Present"})

    if site:
        attendance_filters.update({'site': site})

    # Get attendances in date range and post type
    attendances = frappe.db.get_list("Attendance", attendance_filters, ["operations_shift", "in_time", "out_time", "working_hours"])

    # Compute working hours
    for attendance in attendances:
        hours = 0
        if item.include_actual_hour == 1:
            if attendance.working_hours:
                hours += attendance.working_hours

            elif attendance.in_time and attendance.out_time:
                hours += round((get_datetime(attendance.in_time) - get_datetime(attendance.out_time)).total_seconds() / 3600, 1)

        # Use working hours as duration of shift if no in-out time available in attendance
        else:
            if attendance.operations_shift:
                hours += float(frappe.db.get_value("Operations Shift", {'name': attendance.operations_shift}, ["duration"]))

        item_hours += hours

    # Get employee schedules for remaining days of the month from the invoice due date if due date is before last day
    if current_month and invoice_date < last_day_of_month:
        es_filters = {
            'project': project,
            'operations_role': ['in', operations_role_list],
            'employee_availability': 'Working',
            'date': ['between', (invoice_date, last_day_of_month)]
        }

        if site:
            es_filters.update({'site': site})

        employee_schedules = frappe.db.get_list("Employee Schedule", es_filters, ["shift"])

        # Use item hours as duration of shift
        for es in employee_schedules:
            item_hours += float(frappe.db.get_value("Operations Shift", {'name': es.shift}, ["duration"]))

        # Get any absentees from previous month's invoice date till end of previous month

        previous_invoice_date = cstr(add_to_date(invoice_date, months=-1))
        previous_month_last_day = cstr(get_last_day(add_to_date(getdate(), months=-1)))

        att_filters = {
            'project': project,
            'operations_role': ['in', operations_role_list],
            'status': 'Absent',
            'attendance_date': ['between', (previous_invoice_date, previous_month_last_day)]
        }

        previous_attendances = frappe.db.get_list("Attendance", att_filters, ["operations_shift", "in_time", "out_time", "working_hours"])

        for attendance in previous_attendances:
            hours = 0
            if attendance.operations_shift:
                hours += float(frappe.db.get_value("Operations Shift", {'name': attendance.operations_shift}, ["duration"]))

            item_hours -= hours

    # If total item hours exceed expected hours, apply overtime rate on extra hours
    if item_hours > expected_item_hours:
        normal_amount = item_rate * expected_item_hours
        overtime_amount = contract_overtime_rate * (item_hours - expected_item_hours)

        amount = round(normal_amount + overtime_amount, 3)

    else:
        amount = round(item_hours * item_rate, 3)

    return {
        'item_code': item_code,
        'item_description': item_price,
        'qty': item_hours,
        'uom': item.uom,
        'rate': item_rate,
        'amount': amount,
    }

def get_item_daily_amount(item, project, first_day_of_month, last_day_of_month, invoice_date, contract_overtime_rate, current_month=False, site=None):
    """ This method computes the total number of days worked by employees for a particular service item by referring to
        the attendance for days prior to invoice due date and employee schedules ahead of the invoice due date,
        hence calculating the amount for the service amount.

    Args:
        item: item object
        project: project linked with contract
        first_day_of_month: date of first day of the month
        last_day_of_month: date of last day of the month
        invoice_date: date of invoice due
        contract_overtime_rate: hourly overtime rate specified for the contract

    Returns:
        dict: item amount and item data
    """
    item_code = item.item_code
    item_price = item.item_price
    item_rate = item.rate
    shift_hours = item.shift_hours
    days_in_month = int(last_day_of_month.split("-")[2])

    working_days_in_month = days_in_month - (int(item.days_off) * 4)

    item_days = 0
    expected_item_days = working_days_in_month * cint(item.count)
    amount = 0

    # Get post types with sale item as item code
    operations_role_list = frappe.db.get_list("Operations Role", pluck='name', filters={'sale_item': item_code}) # ==> list of post type names : ['post type A', 'post type B', ...]

    attendance_filters = {}
    if current_month:
        attendance_filters.update({'attendance_date': ['between', (first_day_of_month, add_to_date(invoice_date, days=-1))]})
    else:
        attendance_filters.update({'attendance_date': ['between', (first_day_of_month, last_day_of_month)]})

    attendance_filters.update({'operations_role': ['in', operations_role_list]})
    attendance_filters.update({'project': project})
    attendance_filters.update({'status': "Present"})

    if site:
        attendance_filters.update({'site': site})

    # Get attendances in date range and post type
    attendances = len(frappe.db.get_list("Attendance", pluck='name', filters=attendance_filters))

    item_days += attendances

    # Get employee schedules for remaining days of the month from the invoice due date if due date is before last day
    if current_month and invoice_date < last_day_of_month:
        es_filters = {
            'project': project,
            'operations_role': ['in', operations_role_list],
            'employee_availability': 'Working',
            'date': ['between', (invoice_date, last_day_of_month)]
        }

        if site:
            es_filters.update({'site': site})

        employee_schedules = len(frappe.db.get_list("Employee Schedule", pluck='name', filters=es_filters))

        item_days += employee_schedules

        previous_invoice_date = cstr(add_to_date(invoice_date, months=-1))
        previous_month_last_day = cstr(get_last_day(add_to_date(getdate(), months=-1)))

        att_filters = {
            'project': project,
            'operations_role': ['in', operations_role_list],
            'status': 'Absent',
            'attendance_date': ['between', (previous_invoice_date, previous_month_last_day)]
        }

        previous_attendances = len(frappe.db.get_list("Attendance", att_filters, ["operations_shift", "in_time", "out_time", "working_hours"]))

        item_days -= previous_attendances

    # If total item days exceed expected days, apply overtime rate on extra days
    if item_days > expected_item_days:
        normal_amount = item_rate * expected_item_days

        overtime_days = item_days - expected_item_days
        overtime_amount = contract_overtime_rate * shift_hours * overtime_days

        amount = round(normal_amount + overtime_amount, 3)

    else:
        amount = round(item_days * item_rate, 3)

    return {
        'item_code': item_code,
        'item_description': item_price,
        'qty': item_days,
        'uom': item.uom,
        'rate': item_rate,
        'amount': amount,
    }

def get_item_monthly_amount(item, contract, first_day_of_month, last_day_of_month, invoice_date, current_month=False, site=None):
    """ This method computes the total number of hours worked by employees for a particular service item by referring to
        the attendance for days prior to invoice due date and employee schedules ahead of the invoice due date.
        If the number of days worked for this item is equal to the expected number of days, amount is directly applied as monthly rate.
        If the number of days worked for this item exceeds to the expected number of days, overtime rate is applied for extra days
        the number of days worked for this item is less than the expected number of days, daily rate is computed and deducted from monthly rate.

    Args:
        item: item object
        contract: contract object
        first_day_of_month: date of first day of the month
        last_day_of_month: date of last day of the month
        invoice_date: date of invoice due

    Returns:
        dict: item amount and item data
    """
    days_in_month = int(last_day_of_month.split("-")[2])

    days_off = 0
    if item.off_type == 'Days Off' and item.no_of_days_off:
        days_off = 4 * item.no_of_days_off if item.days_off_category == 'Weekly' else item.no_of_days_off

    working_days_in_month = days_in_month - days_off

    item_days = 0
    expected_item_days = working_days_in_month * cint(item.count)
    amount = 0

    # Get post types with sale item as item code
    # ==> list of post type names : ['post type A', 'post type B', ...]
    operations_role_list = frappe.db.get_list("Operations Role", pluck='name', filters={'sale_item': item.item_code})

    attendance_filters = get_attendance_filter(current_month, invoice_date, first_day_of_month, last_day_of_month, operations_role_list, contract.project, site)

    # Get present attendances in date range and post type and add to item days
    item_days += len(frappe.db.get_list("Attendance", pluck='name', filters=attendance_filters))

    # Get employee schedules for remaining days of the month from the invoice due date if due date is before last day
    if current_month and invoice_date < last_day_of_month:
        es_filters = {
            'project': contract.project,
            'operations_role': ['in', operations_role_list],
            'employee_availability': 'Working',
            'date': ['between', (invoice_date, last_day_of_month)],
        }
        if site:
            es_filters.update({'site': site})

        # Get working employee schedule in date range after the last attendance and add to item days
        item_days += len(frappe.db.get_list("Employee Schedule", pluck='name', filters=es_filters))

        # Find the absents in previous month schedules taken for the invoice and deduct that from the item days
        previous_invoice_date = cstr(add_to_date(invoice_date, months=-1))
        previous_month_last_day = cstr(get_last_day(add_to_date(getdate(), months=-1)))

        att_filters = {
            'project': contract.project,
            'operations_role': ['in', operations_role_list],
            'status': 'Absent',
            'attendance_date': ['between', (previous_invoice_date, previous_month_last_day)]
        }

        item_days -= len(frappe.db.get_list("Attendance", pluck='name', filters=att_filters))

    # If total item days exceed expected days, apply overtime rate on extra days
    if item_days > expected_item_days:
        if item.is_yearly_month:
            # Invoice for the month
            amount =  item.rate * cint(item.count)
        else:
            # contract_overtime_rate is the hourly overtime rate specified in the contract
            overtime_amount = contract.contract_overtime_rate * item.shift_hours * (item_days - expected_item_days)
            amount = round((item.rate + overtime_amount) * cint(item.count), 3)

    elif item_days < expected_item_days:
        if item.is_yearly_month:
            working_days_in_month = 30.41666
        daily_rate = item.rate / working_days_in_month
        missing_days = expected_item_days - item_days

        amount = round(cint(item.count) * item.rate - (daily_rate * missing_days), 3)

    elif item_days == expected_item_days:
        amount = item.rate * cint(item.count)

    return {
        'item_code': item.item_code,
        'item_description': item.item_price,
        'qty': cint(item.count),
        'uom': item.uom or item.rate_type,
        'rate': item.rate,
        'amount': amount,
    }

def get_attendance_filter(invoice_date, first_day_of_month, last_day_of_month, operations_role_list, project, current_month=False, site=None):
    attendance_filters = {}
    if current_month:
        attendance_filters.update({'attendance_date': ['between', (first_day_of_month, add_to_date(invoice_date, days=-1))]})
    else:
        attendance_filters.update({'attendance_date': ['between', (first_day_of_month, last_day_of_month)]})

    attendance_filters.update({'operations_role': ['in', operations_role_list]})
    attendance_filters.update({'project': project})
    attendance_filters.update({'status': "Present"})

    if site:
        attendance_filters.update({'site': site})
    return attendance_filters

def get_separate_invoice_for_sites(contract, date, current_month=False):
    # use date args instead of system date
    first_day_of_month = cstr(get_first_day(date))
    last_day_of_month = cstr(get_last_day(date))

    temp_invoice_year = first_day_of_month.split("-")[0]
    temp_invoice_month = first_day_of_month.split("-")[1]

    if str(contract.due_date).lower() != "end of month":
        invoice_date = temp_invoice_year + "-" + temp_invoice_month + "-" + contract.due_date
    else:
        invoice_date = temp_invoice_year + "-" + temp_invoice_month + "-" + last_day_of_month.split("-")[2]

    project = contract.project
    contract_overtime_rate = contract.overtime_rate

    invoices = {}

    filters = {}

    items = []
    for item in contract.items:
        items.append(item.item_code)

    contract_operations_roles = list(set(frappe.db.get_list("Operations Role", pluck='name', filters={'sale_item': ['in', items]})))

    filters.update({'date': ['between', (first_day_of_month, last_day_of_month)]})
    filters.update({'operations_role': ['in', contract_operations_roles]})
    filters.update({'employee_availability': 'Working'})
    filters.update({'project': project})

    site_list = frappe.db.get_list("Employee Schedule", filters, ["distinct site"])

    for site in site_list:
        if site.site:
            site_item_amounts = []
            for item in contract.items:
                item_group = str(item.subitem_group)

                if item_group.lower() == "service":

                    if item.uom == "Hourly":
                        item_data = get_item_hourly_amount(item, project, first_day_of_month, last_day_of_month, invoice_date, contract_overtime_rate, current_month, site.site)
                        site_item_amounts.append(item_data)

                    if item.uom == "Daily":
                        item_data = get_item_daily_amount(item, project, first_day_of_month, last_day_of_month, invoice_date, contract_overtime_rate, current_month, site.site)
                        site_item_amounts.append(item_data)

                    if item.rate_type == "Monthly":
                        item_data = get_item_monthly_amount(item, contract, first_day_of_month, last_day_of_month, invoice_date, current_month, site.site)
                        site_item_amounts.append(item_data)

            invoices[site.site] = site_item_amounts

    return invoices

def get_single_invoice_for_separate_sites(contract, date, current_month=False):
    # use date args instead of system date
    first_day_of_month = cstr(get_first_day(date))
    last_day_of_month = cstr(get_last_day(date))

    temp_invoice_year = first_day_of_month.split("-")[0]
    temp_invoice_month = first_day_of_month.split("-")[1]

    if str(contract.due_date).lower() != "end of month":
        invoice_date = temp_invoice_year + "-" + temp_invoice_month + "-" + contract.due_date
    else:
        invoice_date = temp_invoice_year + "-" + temp_invoice_month + "-" + last_day_of_month.split("-")[2]

    project = contract.project
    contract_overtime_rate = contract.overtime_rate

    items = []
    for item in contract.items:
        items.append(item.item_code)

    contract_operations_roles = list(set(frappe.db.get_list("Operations Role", pluck='name', filters={'sale_item': ['in', items]})))

    site_items = {}

    filters = {}
    filters.update({'date': ['between', (first_day_of_month, last_day_of_month)]})
    filters.update({'operations_role': ['in', contract_operations_roles]})
    filters.update({'employee_availability': 'Working'})
    filters.update({'project': project})

    site_list = frappe.db.get_list("Employee Schedule", filters, ["distinct site"])

    for site in site_list:
        if site.site:
            for item in contract.items:
                item_group = str(item.subitem_group)

                if item_group.lower() == "service":

                    if item.uom == "Hourly":
                        item_data = get_item_hourly_amount(item, project, first_day_of_month, last_day_of_month, invoice_date, contract_overtime_rate, current_month, site.site)
                        site_items[site.site] = item_data

                    if item.uom == "Daily":
                        item_data = get_item_daily_amount(item, project, first_day_of_month, last_day_of_month, invoice_date, contract_overtime_rate, current_month, site.site)
                        site_items[site.site] = item_data

                    if item.rate_type == "Monthly":
                        item_data = get_item_monthly_amount(item, contract, first_day_of_month, last_day_of_month, invoice_date, current_month, site.site)
                        site_items[site.site] = item_data
    return site_items


def calculate_item_values(doc):
    if not doc.discount_amount_applied:
        for item in doc.doc.get("items"):
            doc.doc.round_floats_in(item)

            if item.discount_percentage == 100:
                item.rate = 0.0
            elif item.price_list_rate:
                if not item.rate or (item.pricing_rules and item.discount_percentage > 0):
                    item.rate = flt(item.price_list_rate *
                        (1.0 - (item.discount_percentage / 100.0)), item.precision("rate"))
                    item.discount_amount = item.price_list_rate * (item.discount_percentage / 100.0)
                elif item.discount_amount and item.pricing_rules:
                    item.rate =  item.price_list_rate - item.discount_amount

            if item.doctype in ['Quotation Item', 'Sales Order Item', 'Delivery Note Item', 'Sales Invoice Item', 'POS Invoice Item', 'Purchase Invoice Item', 'Purchase Order Item', 'Purchase Receipt Item']:
                item.rate_with_margin, item.base_rate_with_margin = doc.calculate_margin(item)
                if flt(item.rate_with_margin) > 0:
                    item.rate = flt(item.rate_with_margin * (1.0 - (item.discount_percentage / 100.0)), item.precision("rate"))

                    if item.discount_amount and not item.discount_percentage:
                        item.rate = item.rate_with_margin - item.discount_amount
                    else:
                        item.discount_amount = item.rate_with_margin - item.rate

                elif flt(item.price_list_rate) > 0:
                    item.discount_amount = item.price_list_rate - item.rate
            elif flt(item.price_list_rate) > 0 and not item.discount_amount:
                item.discount_amount = item.price_list_rate - item.rate

            item.net_rate = item.rate

            # Amount is only recalculated for refundable Sales Invoice rows. Other rows (for example
            # fixed-fee contract invoices) deliberately keep the amount they arrived with.
            if item.doctype == "Sales Invoice Item" and item.get("custom_refundable"):
                if not item.qty and doc.doc.get("is_return"):
                    item.amount = flt(-1 * item.rate, item.precision("amount"))
                else:
                    item.amount = flt(item.rate * item.qty, item.precision("amount"))

                set_selling_margin_display(doc, item)

            item.net_amount = item.amount

            doc._set_in_company_currency(item, ["price_list_rate", "rate", "net_rate", "amount", "net_amount"])

            item.item_tax_amount = 0.0


def set_selling_margin_display(doc, item):
    """Fill custom_base_amount (cost x qty) and custom_margin_display ("10%" or "2.000 KD")
    on a refundable Sales Invoice Item so base, margin and net amount print separately."""
    margin_type = item.get("custom_margin_type")
    margin = flt(item.get("custom_margin_rate_or_amount"))

    if margin_type:
        base_rate = flt(item.price_list_rate) or flt(item.rate)
    else:
        base_rate = flt(item.rate)
    item.custom_base_amount = flt(base_rate * flt(item.qty), item.precision("amount"))

    if margin_type == "Percentage":
        item.custom_margin_display = "{0:g}%".format(flt(margin, 3))
    elif margin_type == "Amount":
        currency = doc.doc.get("currency")
        item.custom_margin_display = "{0:.3f} {1}".format(
            flt(margin), "KD" if currency in (None, "", "KWD") else currency
        )
    else:
        item.custom_margin_display = ""


# GET DELIVERY NOTE FOR CONTRACTS
def get_delivery_note(contracts, date):
    # retrieve delivery note for requesting contracts.
    posting_date = date
    first_day = frappe.utils.get_first_day(posting_date)
    last_day = frappe.utils.get_last_day(posting_date)
    actual_last_date = frappe.utils.get_last_day(posting_date)
    return frappe.db.sql(f"""
        SELECT dni.item_code, dni.item_name, dni.rate, dni.amount, dn.name,
            dn.posting_date, dni.site, dni.project, dni.qty, dni.uom, dni.description
        FROM `tabDelivery Note` dn JOIN `tabDelivery Note Item` dni
        ON dni.parent=dn.name
        WHERE dn.contracts="{contracts.name}" AND dn.project="{contracts.project}"
        AND dn.customer="{contracts.client}" AND posting_date
        BETWEEN '{first_day}' AND '{last_day}' AND dn.status='To Bill';
    ;""", as_dict=1)


def get_active_contracts_for_project(project):
    contracts_exists = frappe.db.exists('Contracts', {'project': project, 'workflow_state': 'Active'})
    if contracts_exists:
        return frappe.get_doc('Contracts', contracts_exists)
    return False


def get_due_contracts():
    #Get all the contracts that are due to expire today and send a reminder to the relevant parties
    pass

@frappe.whitelist()
def send_contract_reminders(is_scheduled_event=True):
    """
    Generate Reminders for Contract Termination Decision Period and Contract End Internal Notification periods.

    Args:
        is_scheduled_event -> Boolean (Default True) If method is triggered from anywhere else than the scheduled event, Pass "False" to avoid email trigger check from "ONEFM General Setting"
    """
    try:
        contracts_due_internal_notification = frappe.get_all("Contracts",{'contract_end_internal_notification_date':getdate(), 'workflow_state': 'Active'},['contract_end_internal_notification',\
            'contract_end_internal_notification_date', 'contract_termination_decision_period','contract_termination_decision_period_date','name','start_date','end_date','duration','client', 'contract'])

        action_users = frappe.get_all("Action User", {"parent": "ONEFM General Setting", "parenttype": "ONEFM General Setting"}, pluck="user")
        users = list(set(action_users))
        if not users:
            return

        if contracts_due_internal_notification:
            # CC the configured group mailboxes (e.g. Finance and Legal) so both
            # departments are automatically informed of expiring/renewing contracts.
            # Recipients/CC are identical for every contract email.
            cc = users[1:] if len(users) > 1 else []
            for email in get_contract_notification_cc():
                if email not in cc and email != users[0]:
                    cc.append(email)

            # Send a separate, individual email for each expiring contract so that
            # every contract's renewal can be tracked and processed on its own,
            # rather than grouping multiple contracts into a single email.
            for i in contracts_due_internal_notification:
                try:
                    contract_context = {
                        "project": i.client,
                        "contract_end_internal_notif_period": get_field_with_label("Contracts", "contract_end_internal_notification", i.contract_end_internal_notification),
                        "start_date": get_date_str(i.start_date) if i.start_date else None,
                        "contract_end_internal_notif_date": get_field_with_label("Contracts", "contract_end_internal_notification_date", get_date_str(i.contract_end_internal_notification_date) if i.contract_end_internal_notification_date else None),
                        "contract_termination_decision_period": get_field_with_label("Contracts", "contract_termination_decision_period", i.contract_termination_decision_period),
                        "contract_termination_decision_date": get_field_with_label("Contracts", "contract_termination_decision_period_date", get_date_str(i.contract_termination_decision_period_date) if i.contract_termination_decision_period_date else None),
                        "end_date": get_date_str(i.end_date) if i.end_date else None,
                        "duration": i.duration,
                        "document_id": i.name,
                        "link": frappe.utils.get_url_to_form("Contracts", i.name),
                        "attachment": frappe.utils.get_url(i.contract) if i.contract else None
                    }

                    # Reuse the existing template (it iterates contracts_list) with a
                    # single contract so the subject and body keep the current structure.
                    context = {"contracts_list": [contract_context]}
                    msg = frappe.render_template('one_fm/templates/emails/contracts_reminder.html', context=context)

                    sendemail(
                        recipients=[users[0]],
                        cc=cc or None,
                        subject="Contract Internal Notification Period for Expiring Contracts — {0}".format(i.name),
                        content=msg, is_scheduler_email=is_scheduled_event,
                        expose_recipients="header"
                    )
                except Exception:
                    # Log and continue so one failing contract does not block the rest.
                    frappe.log_error(
                        message=frappe.get_traceback(),
                        title="Contract Reminder Error: {0}".format(i.name)
                    )
    except Exception as e:
        frappe.log_error(message=str(e), title="Contract Reminder Error")

@frappe.whitelist()
def renew_contracts_by_termination_date():
    """
    Renew an existing contract by the Termination date
    """
    all_due_contracts = frappe.get_all("Contracts",{'workflow_state': 'Active','is_auto_renewal':1,'contract_termination_decision_period_date':getdate()},\
        ['contract_end_internal_notification','contract_termination_decision_period','start_date','name','end_date','project'])
    if all_due_contracts:

        for each in all_due_contracts:
            old_start_date = each.start_date
            old_end_date = each.end_date
            contract_doc = frappe.get_doc('Contracts', each.name)
            contract_date = contract_doc.append('contract_date')
            contract_date.contract_start_date = contract_doc.start_date
            contract_date.contract_end_date = contract_doc.end_date
            duration = date_diff(contract_doc.end_date, contract_doc.start_date)
            contract_doc.start_date = add_days(contract_doc.end_date, 1)
            contract_doc.end_date = add_days(contract_doc.end_date, duration+1)
            contract_doc.save()
            frappe.db.commit()

            frappe.enqueue(prepare_employee_schedules,project=each.project,old_start=old_start_date,\
                old_end=old_end_date,new_start=contract_doc.start_date,new_end=contract_doc.end_date,\
                duration=int(duration)+1,queue='long',timeout=6000,job_name=f"Creating Employee Schedules for {each.project}")

        #Get all operations post that belong to a project and recreate the post schedule for that period

        relevant_projects = [i.project for i in all_due_contracts] if all_due_contracts else []
        all_operations_post = frappe.get_all("Operations Post",{'project':['IN',relevant_projects]})
        all_operations_post_ = [frappe.get_doc("Operations Post",i.name) for i in all_operations_post]

        if all_operations_post_:
            frappe.enqueue(create_post_schedules, operations_posts=all_operations_post_, queue="long",job_name = 'Create Post Schedules')



def create_post_schedules(operations_posts):
    from one_fm.operations.doctype.operations_post.operations_post import create_post_schedule_for_operations_post
    list(map(create_post_schedule_for_operations_post,operations_posts))




def prepare_employee_schedules(project,old_start,old_end,new_start,new_end,duration):
    """
    Create Employee schedules on contracts termination based on previously created schedules

    Args:
        project: Valid Project
    """
    previous_schedules = frappe.db.sql("""
        SELECT 
            ts.employee, ts.employee_availability, ts.employee_name, ts.department, ts.date,
            ts.operations_role, ts.post_abbrv, ts.shift, ts.shift_type, ts.site, ts.roster_type
        FROM 
            `tabEmployee Schedule` ts
        INNER JOIN 
            `tabEmployee` emp 
        ON 
            ts.employee = emp.name
        WHERE 
            ts.project = %s 
            AND emp.status = %s 
            AND ts.date BETWEEN %s AND %s
    """, (project, "Active", old_start, old_end), as_dict=1)
    
    if previous_schedules:
        for each in previous_schedules:
            old_schedule_date = each.date
            new_date = add_days(old_schedule_date,duration)
            if not frappe.db.exists("Employee Schedule",{'employee':each.employee,'date':new_date}):
                if add_days(each.date,duration)>=getdate(new_start) and add_days(each.date,duration) <=getdate(new_end):
                    each.doctype = "Employee Schedule"
                    each.date = add_days(old_schedule_date,duration)
                    new_doc = frappe.get_doc(each)
                    new_doc.insert()
                    frappe.db.commit()
                else:
                    continue


def calculate_rate_for_daily_rate_type(obj, period):
    date = datetime.strptime(period, "%Y-%m-%d")
    first_day = date.replace(day=1).date()
    _, last_date = calendar.monthrange(date.year, date.month)
    last_day = date.replace(day=last_date).date()
    the_roles_list = frappe.db.get_list("Operations Role", {"sale_item": obj.item_code}, pluck="name")
    the_attendance_count = frappe.db.count("Attendance", {"operations_role": ["in", the_roles_list], "status": "Present", "attendance_date": ["between", [first_day, last_day]]})
    return {
        "item_code": obj.item_code,
        "rate": obj.rate,
        "uom": obj.uom,
        "amount": obj.rate * the_attendance_count,
        "item_name": obj.item_name,
        "qty": the_attendance_count
    }


def cancel_unselected_day_schedules(contract_doc):
    """
    When specific operating days are unchecked on a Contract Items Operation row,
    cancel all future Planned post schedules that fall on those now-excluded weekdays.
    Reads from contract_items_operation (not items) since weekday flags live there.
    """
    day_fields = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    today = getdate()

    old_doc = contract_doc.get_doc_before_save()
    if not old_doc:
        return

    old_ops_map = {item.name: item for item in (old_doc.contract_items_operation or [])}

    for item in (contract_doc.contract_items_operation or []):
        if not item.select_specific_days:
            continue

        old_item = old_ops_map.get(item.name)
        if not old_item:
            continue

        if not old_item.select_specific_days:
            continue

        unchecked = {
            i for i, f in enumerate(day_fields)
            if old_item.get(f) and not item.get(f)
        }

        if not unchecked:
            continue

        operations_roles = frappe.db.get_list("Operations Role",
            filters={
                "project": contract_doc.project,
                "sale_item": item.item_code,
                "status": "Active"
            },
            pluck="name"
        )

        if not operations_roles:
            continue

        operations_posts = frappe.db.get_list("Operations Post",
            filters={
                "project": contract_doc.project,
                "post_template": ["in", operations_roles],
                "status": "Active"
            },
            pluck="name"
        )

        if not operations_posts:
            continue

        future_schedules = frappe.db.get_list("Post Schedule",
            filters={
                "post": ["in", operations_posts],
                "date": [">=", today],
                "post_status": "Planned"
            },
            fields=["name", "date"]
        )

        names_to_cancel = [
            s.name for s in future_schedules
            if getdate(s.date).weekday() in unchecked
        ]

        if names_to_cancel:
            frappe.db.sql("""
                UPDATE `tabPost Schedule`
                SET post_status = 'Cancelled', modified = %s, modified_by = %s
                WHERE name IN ({})
            """.format(",".join(["%s"] * len(names_to_cancel))),
                [now(), frappe.session.user] + names_to_cancel
            )
            frappe.db.commit()

@frappe.whitelist()
def set_contract_inactive(contract_name: str, contract_end_date: str):
	"""Set a contract's end date and transition to Inactive.

	If contract_end_date is in the future, the contract stays Active
	and the daily scheduler (auto_deactivate_contracts) will transition
	it to Inactive once the date passes.  If the date is today or in
	the past, the transition happens immediately.

	Args:
		contract_name: Name of the Contracts document.
		contract_end_date: The new Contract End Date (YYYY-MM-DD).
	"""
	frappe.only_for("Finance Manager")

	doc = frappe.get_doc("Contracts", contract_name)

	if doc.workflow_state != "Active":
		frappe.throw(_("Only Active contracts can be set to Inactive."))

	end_date = getdate(contract_end_date)

	# Update end date and uncheck auto renewal
	doc.end_date = end_date
	doc.is_auto_renewal = 0

	if end_date <= getdate(today()):
		# Immediate transition — end date is today or in the past
		doc.workflow_state = "Inactive"
		doc.flags.ignore_validate = True
		doc.save(ignore_permissions=True)
		doc.add_comment("Workflow", _("Inactive"))
		frappe.db.commit()
		frappe.msgprint(
			_("Contract {0} has been set to Inactive.").format(contract_name),
			alert=True,
			indicator="green",
		)
	else:
		# Deferred transition — keep Active, scheduler will handle it
		doc.flags.ignore_workflow = True
		doc.flags.ignore_validate = True
		doc.save(ignore_permissions=True)
		frappe.db.commit()
		frappe.msgprint(
			_("Contract End Date updated to {0}. The contract will remain Active until that date.").format(
				frappe.format(end_date, {"fieldtype": "Date"})
			),
			alert=True,
			indicator="blue",
		)

	return {"success": True}


@frappe.whitelist()
def set_contract_active(contract_name: str, new_start_date: str, new_end_date: str):
	"""Re-activate an Inactive contract by setting new start/end dates.

	Transitions the contract from Inactive back to Draft so the Sales
	Manager can follow the normal approval workflow to re-activate it.

	Args:
		contract_name: Name of the Contracts document.
		new_start_date: The new Contract Start Date (YYYY-MM-DD).
		new_end_date: The new Contract End Date (YYYY-MM-DD).
	"""
	frappe.only_for(["Sales Manager", "Finance Manager"])

	doc = frappe.get_doc("Contracts", contract_name)

	if doc.workflow_state != "Inactive":
		frappe.throw(_("Only Inactive contracts can be set as Active."))

	start = getdate(new_start_date)
	end = getdate(new_end_date)

	if end <= start:
		frappe.throw(_("New End Date must be after the New Start Date."))

	doc.start_date = start
	doc.end_date = end
	doc.workflow_state = "Draft"
	doc.flags.ignore_validate = True
	doc.save(ignore_permissions=True)
	doc.add_comment("Workflow", _("Draft"))
	frappe.db.commit()

	frappe.msgprint(
		_("Contract {0} has been set to Draft with new dates.").format(contract_name),
		alert=True,
		indicator="green",
	)

	return {"success": True}


def auto_deactivate_contracts():
	"""Scheduled task: transition Active contracts past their end date to Inactive.

	Runs daily. Finds all Contracts with workflow_state='Active' whose
	end_date is strictly before today and sets them to Inactive.
	"""
	contracts = frappe.get_all(
		"Contracts",
		filters={
			"workflow_state": "Active",
			"end_date": ["<", today()],
		},
		pluck="name",
	)

	for contract_name in contracts:
		try:
			doc = frappe.get_doc("Contracts", contract_name)
			doc.workflow_state = "Inactive"
			doc.flags.ignore_workflow = True
			doc.flags.ignore_validate = True
			doc.save(ignore_permissions=True)
			doc.add_comment("Workflow", _("Inactive"))
			frappe.db.commit()
		except ContractDeactivationBlocked as e:
			frappe.db.rollback()
			notify_deactivation_blocked(contract_name, str(e))
		except Exception:
			frappe.log_error(
				title=_("Auto Deactivate Contract Error: {0}").format(contract_name),
			)
			frappe.db.rollback()


def notify_deactivation_blocked(contract_name, reason):
	"""Email the inactivation recipients why the daily job left a contract Active."""
	recipients = frappe.get_doc("Contracts", contract_name).get_inactivation_recipients()
	if not recipients:
		return
	sendemail(
		recipients=recipients,
		subject=_("Contract {0} could not be set to Inactive").format(contract_name),
		content=reason,
		reference_doctype="Contracts",
		reference_name=contract_name,
	)
	frappe.db.commit()


def purge_future_schedules(contract):
	"""Delete Employee and Post Schedules from tomorrow on for an Inactive contract's project.
	Today and the past are left untouched."""
	project = frappe.db.get_value("Contracts", contract, "project")
	if not project:
		return
	tomorrow = add_days(today(), 1)

	ES = frappe.qb.DocType("Employee Schedule")
	Shift = frappe.qb.DocType("Operations Shift")
	future = (ES.date >= tomorrow) & (
		(ES.project == project)
		| ES.shift.isin(frappe.qb.from_(Shift).select(Shift.name).where(Shift.project == project))
	)

	frappe.qb.from_(ES).delete().where(future).run()

	PS = frappe.qb.DocType("Post Schedule")
	frappe.qb.from_(PS).delete().where(PS.project == project).where(PS.date >= tomorrow).run()
	frappe.db.commit()


def rebuild_post_schedules(posts):
	"""Recreate Post Schedules for reactivated posts; the builder skips dates that already exist."""
	from one_fm.operations.doctype.operations_post.operations_post import create_post_schedule_for_operations_post

	for post in posts:
		create_post_schedule_for_operations_post(frappe.get_doc("Operations Post", post))
