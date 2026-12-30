# Copyright (c) 2021, ONE FM and Contributors
# For license information, please see license.txt

import frappe
from frappe.utils import today
from frappe import _
from frappe.model.document import Document
from erpnext.stock.doctype.quick_stock_balance.quick_stock_balance import get_stock_item_details

class ItemReservation(Document):

	def validate(self):
		self.check_date()
		self.check_qty()
		# self.check_balance()
		# self.validate_reservation_date()

	def before_submit(self):
		self.status = 'Active'


	def check_date(self):
		# check for backdating
		if(self.from_date < today() or self.to_date < today()):
			frappe.throw(_('You cannot backdate reservation date.'))

	def check_qty(self):
		# validate qty must be greater than 0
		if(self.qty<=0):
			frappe.throw(_('You cannot reserve 0 or less item.'))

	def check_balance(self):
		# check item balance against reservation qty
		item_balance = _get_item_balance(self.item_code).get('total', 0)
		if(item_balance < self.qty):
			frappe.throw(
				_(f"""
					Reservation QTY <b>{self.qty}</b> is greater than available QTY <b>{item_balance}</b>
					<br>for item <b>{self.item_code}</b>.
				""")
			)

	def validate_reservation_date(self):
		# validate no reservation within selected date range
		Reservation = frappe.qb.DocType("Item Reservation")
		covers_from = (Reservation.from_date <= self.from_date) & (Reservation.to_date >= self.from_date)
		covers_to = (Reservation.from_date <= self.to_date) & (Reservation.to_date >= self.to_date)
		reservations = (
			frappe.qb.from_(Reservation)
			.select(Reservation.name, Reservation.from_date, Reservation.to_date)
			.where(Reservation.item_code == self.item_code)
			.where(Reservation.docstatus == 1)
			.where(Reservation.status == "Active")
			.where(covers_from | covers_to)
		).run(as_dict=True)
		if(reservations):
			print(reservations)
			doc = frappe.get_doc(self.doctype, reservations[0].name)
			if(doc.name!=self.name):
				frappe.throw(_(f"""
					A reservation for <b>{self.item_code}</b> already book between<br>
					<b>{reservations[0].from_date}</b> and <b>{reservations[0].to_date}</b>
					<br> <a href="{doc.get_url()}"><b>{doc.name}</b></a>
				"""))

	@frappe.whitelist()
	def close_reservation(self):
		self.db_set('status', 'Completed')
		return True

	@frappe.whitelist()
	def update_reservation(self, qty, field, type):
		print(qty, field, type, '\n', self.get(field))
		if(type=='reduce' and field=='qty'):
			self.db_set(field, self.get(field)-qty)
		elif(type=='increase' and field=='qty'):
			self.db_set(field, self.get(field)+qty)
		elif(type=='issue' and field=='issued_qty'):
			self.db_set(field, self.get(field)-qty)
		self.reload()
		if(self.issued_qty==self.qty):
			self.db_set('status', 'Completed')
		self.reload()
		return True

	@frappe.whitelist()
	def update_issue(self, qty, field, type):
		print(qty, field, type, self.get('issued_qty'), '\n')
		if(type=='reduce' and field=='issued_qty'):
			if(qty>=self.qty or qty<=0 or
					((qty-self.issued_qty)>self.issued_qty)):
				frappe.throw(_("""
					QTY to be reduced cannot be greater than reserved QTY nor <br>
					greater than issued QTY.
				"""))
			else:
				self.db_set(field, self.get('issued_qty')-qty)
		elif(type=='increase' and field=='issued_qty'):
			if(self.qty<qty or ((qty+self.issued_qty) > self.qty)):
				frappe.throw(_(f"""
					QTY to be issued <b>{qty}</b> must be less or equal to
					reserved QTY <b>{self.qty}</> or your value may have exceed issued QTY.
				"""))
			else:
				self.db_set(field, self.get('issued_qty')+qty)
		self.reload()
		if(self.issued_qty==self.qty):
			self.db_set('status', 'Completed')
			frappe.msgprint(f"""
				This reservation has be closed.
			""")
		self.reload()
		return True





@frappe.whitelist()
def get_item_balance(item_code: str):
	frappe.has_permission("Item Reservation", "read", throw=True)
	return _get_item_balance(item_code)


def _get_item_balance(item_code: str) -> dict:
	# get item balance from all warehouse
	total = 0
	for warehouse in frappe.get_all("Warehouse", filters={"is_group": 0}, pluck="name"):
		total += get_stock_item_details(
			warehouse, today(),
			item=item_code, barcode=None
		)['qty']
	return {'total':total}


@frappe.whitelist()
def get_rfm_items(doctype: str, txt: str, searchfield: str, start: int, page_len: int, filters: dict | None = None):
	frappe.has_permission("Item Reservation", "read", throw=True)
	source = frappe.get_doc(doctype, txt)
	source.check_permission("read")
	res = [[i.item_code, i.item_name] for i in source.items]
	if not res:
		Item = frappe.qb.DocType("Item")
		res = frappe.qb.from_(Item).select(Item.name, Item.item_name).run()
	return res
