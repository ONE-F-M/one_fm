# Copyright (c) 2021 Anthony Emmanuel and contributors
# For license information, please see license.txt

import frappe
from frappe import enqueue
from frappe.utils import today

def clear_reservations():
    """
        clear complete reservations whose to_date
        greater than today.
    """
    Reservation = frappe.qb.DocType('Item Reservation')
    (
        frappe.qb.update(Reservation)
        .set(Reservation.status, 'Completed')
        .where(Reservation.status == 'Active')
        .where(Reservation.to_date < today())
    ).run()
    frappe.reload_doctype('Item Reservation')

def queue_reservation():
    enqueue("one_fm.purchase.doctype.item_reservation.tasks.clear_reservations")
