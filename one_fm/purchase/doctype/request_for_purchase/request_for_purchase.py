# -*- coding: utf-8 -*-
# Copyright (c) 2020, ONE FM and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe, json
from frappe import _
from frappe.model.document import Document
from frappe.model.mapper import get_mapped_doc
from frappe.query_builder.functions import Sum
from pypika import Case
from frappe.utils import nowdate, getdate, get_url, get_fullname, today
from one_fm.data import flt
from one_fm.processor import sendemail
from frappe.utils.user import get_users_with_role
from frappe.permissions import has_permission
from one_fm.api.doc_events import get_employee_user_id
from one_fm.utils import get_users_with_role_permitted_to_doctype

class RequestforPurchase(Document):
	def onload(self):
		self.set_onload('exists_qfs', False)
		if frappe.db.get_value('Quotation From Supplier', {'request_for_purchase': self.name}, 'name'):
			self.set_onload('exists_qfs', True)

	def on_submit(self):
		self._update_linked_rfm_quantities()
		update_rfp_status(self.name)

	def on_update_after_submit(self):
		self._update_linked_rfm_quantities()
		update_rfp_status(self.name)
  
	def after_insert(self):
		self._update_linked_rfm_quantities()
  
	def on_update(self):
		self._update_linked_rfm_quantities()
  
	def on_trash(self):
		self._update_linked_rfm_quantities(delete_event=True)
  
	def on_cancel(self):
		self._update_linked_rfm_quantities(delete_event=True)

	def validate(self):
		# Enforce business rules for currency edit restrictions
		self._enforce_currency_change_rules()
		self.validate_conversion_factors()
		self.calculate_stock_quantities()
		self.calculate_stock_rates()
		self.calculate_item_values()
		self.calculate_totals()

	def _enforce_currency_change_rules(self):
		"""Prevent changing `currency` when status is 'Partially Ordered' or 'Ordered'.
		Allows edits when status is 'To Order' as per business rule.
		"""
		# Only relevant for submitted documents
		if getattr(self, 'docstatus', 0) != 1:
			return
		# Block currency changes when status is Partially Ordered or Ordered
		if getattr(self, 'status', '') in ('Partially Ordered', 'Ordered'):
			previous = self.get_doc_before_save()
			if previous and ((previous.currency != self.currency) or (previous.exchange_rate != self.exchange_rate)):
				frappe.throw(
					_("Currency/Exchange Rate cannot be changed when Request for Purchase status is 'Ordered' or 'Partially Ordered'."),
					title=_("Currency/Exchange Rate Change Not Allowed"),
				)

	def validate_items_to_order(self):
		if not self.items_to_order:
			frappe.throw(_("Fill Items to Order!"))
		no_item_code_in_items_to_order = [item.idx for item in self.items_to_order if (not item.item_code or not item.supplier)]
		if no_item_code_in_items_to_order and len(no_item_code_in_items_to_order) > 0:
			frappe.throw(_("Set Item Code/Supplier in <b>Items to Order</b> rows {0}".format(no_item_code_in_items_to_order)))

		# Get items qty is greater than the requested qty
		items = [item.idx for item in self.items_to_order if (item.qty_requested and item.qty_requested < item.qty)]
		if items and len(items) > 0:
			frappe.throw(_("Items <b>Items Order</b> are greater in quantity than requested in rows {0}".format(items)))

		
	@frappe.whitelist()
	def make_purchase_order_for_quotation(self, warehouse=None):
		self.validate_items_to_order()
		created_pos = []
		skipped_items = []
		
		if self.items_to_order:
			wh = warehouse if warehouse else self.warehouse
			
			supplier_groups = {}
			for item in self.items_to_order:
				if item.supplier not in supplier_groups:
					supplier_groups[item.supplier] = []
				
				supplier_groups[item.supplier].append({
					"item_code": item.item_code,
					"qty": item.qty,
					"rate": item.rate,
					"delivery_date": item.delivery_date,
					"uom": item.uom,
					"stock_uom": item.stock_uom,
					"conversion_factor": item.conversion_factor or 1,
					"stock_qty": item.stock_qty,
					"stock_rate": item.stock_rate,
					"description": item.description,
					"warehouse": item.t_warehouse if item.t_warehouse else wh,
					"quotation": item.quotation,
					"item_name": getattr(item, 'item_name', None),
					"is_refundable": getattr(item, 'is_refundable', 0),
					"margin_known": getattr(item, 'margin_known', ''),
					"margin_type": getattr(item, 'margin_type', ''),
					"margin_rate_or_amount": getattr(item, 'margin_rate_or_amount', 0)
				})
			
			for supplier, items_list in supplier_groups.items():
				po = create_purchase_order(
					supplier=supplier,
					request_for_purchase=self.name,
					warehouse=wh,
					items_list=items_list,
					rfp_doc=self.as_dict()
				)
				
				if po:
					created_pos.append(po.name)
				else:
					skipped_items.extend([item["item_code"] for item in items_list])
		
		if created_pos:
			frappe.msgprint(f"Created Purchase Orders: {', '.join(created_pos)}")
		
		if skipped_items:
			frappe.msgprint(f"Skipped items (no pending quantity): {', '.join(skipped_items)}")
		
		return {
			'created_pos': created_pos,
			'skipped_items': skipped_items
		}

	@frappe.whitelist()
	def notify_the_rfm_requester(self):
		rfm = frappe.get_doc('Request for Material', self.request_for_material)
		page_link = get_url(rfm.get_url())
		message = "Not able to fulfil the RFM <a href='{0}'>{1}</a>".format(page_link, rfm.name)
		message += "<br/> due to lack of availabilty of the item(s) listed below with the specification"
		message += "<ul>"
		for item in self.items:
			availabilty = False
			for items_to_order in self.items_to_order:
				if item.item_name == items_to_order.item_name:
					availabilty = True
			if not availabilty:
				message += "<li>" + item.item_name +"</li>"
		message += "</ul>"
		subject = "Not able to fulfil the RFM <a href='{0}'>{1}</a>".format(page_link, rfm.name)
		sendemail(recipients=[rfm.requested_by], subject=subject, message=message, reference_doctype=rfm.doctype, reference_name=rfm.name)
		create_notification_log(subject, message, [rfm.requested_by], rfm)
		self.db_set('notified_the_rfm_requester', True)
		frappe.msgprint(_("Notification sent to RFM Requester"))

	def validate_rfm_quantity(self):
		for one in self.items_to_order:
			rfm_qty = None
			total_qty = 0
			
			if one.request_for_material_item:
				other_rfp_quotation_items = frappe.get_all(
					"Request for Purchase Quotation Item",
					{
						'request_for_material_item': one.request_for_material_item,
						'parent': ['!=', self.name],
						'docstatus': ['!=', 2]
					},
					['parent', 'qty', 'stock_qty', 'uom', 'stock_uom', 'conversion_factor']
				)
				
				if other_rfp_quotation_items:
					for row in other_rfp_quotation_items:
						if row.stock_qty and row.stock_qty > 0:
							total_qty += row.stock_qty
						elif row.uom and row.stock_uom and row.uom != row.stock_uom and row.conversion_factor:
							total_qty += row.qty * row.conversion_factor
						else:
							total_qty += row.qty
				
				if one.stock_qty and one.stock_qty > 0:
					total_qty += one.stock_qty
				elif one.uom and one.stock_uom and one.uom != one.stock_uom and one.conversion_factor:
					total_qty += one.qty * one.conversion_factor
				else:
					total_qty += one.qty
				
				rfm_item = frappe.db.get_value(
					"Request for Material Item",
					one.request_for_material_item,
					["qty", "custom_pending_quantity", "stock_qty"],
					as_dict=True
				)
				
				if rfm_item:
					rfm_qty = rfm_item.stock_qty if rfm_item.stock_qty else rfm_item.qty
				else:
					continue
				
				if total_qty > rfm_qty:
					current_item_qty = one.stock_qty if (one.stock_qty and one.stock_qty > 0) else one.qty
					stock_uom_label = one.stock_uom if one.stock_uom else one.uom
					
					frappe.throw(
						_("Row {0}: Setting quantity as <b>{1} {2}</b> (Stock Qty: <b>{3} {4}</b>) for item <b>{5}</b> will make the total quantity from across various Requests for Purchase as <b>{6} {4}</b> and will exceed the quantity <b>{7} {4}</b> in the linked Request for Material").format(
							one.idx,
							one.qty,
							one.uom or '',
							current_item_qty,
							stock_uom_label,
							one.item_name,
							total_qty,
							rfm_qty
						),
						title=_("Quantity Exceeds Pending Quantity")
					)


	def _update_linked_rfm_quantities(self, delete_event=False):
		"""
		Recalculates the custom_rfp_quantity and custom_pending_quantity
		on the source Request for Material based on all linked RFPs.
		Uses stock_qty from Request for Purchase Quotation Item.
		This method is called from hooks to ensure data is always in sync.
		"""
		self.validate_rfm_quantity()
		if not self.request_for_material:
			return

		rfm_name = self.request_for_material

		Row = frappe.qb.DocType("Request for Purchase Quotation Item")
		Rfp = frappe.qb.DocType("Request for Purchase")
		stock_qty = (
			Case()
			.when(Row.stock_qty.isnotnull() & (Row.stock_qty > 0), Row.stock_qty)
			.when((Row.uom != Row.stock_uom) & Row.conversion_factor.isnotnull(), Row.qty * Row.conversion_factor)
			.else_(Row.qty)
		)
		query = (
			frappe.qb.from_(Row)
			.inner_join(Rfp).on(Row.parent == Rfp.name)
			.select(Row.request_for_material_item, Sum(stock_qty).as_("total_rfp_qty"))
			.where(Rfp.request_for_material == rfm_name)
			.where(Rfp.docstatus != 2)
			.where(Row.request_for_material_item.isnotnull())
			.groupby(Row.request_for_material_item)
		)
		if delete_event:
			query = query.where(Rfp.name != self.name)
		rfp_item_totals = query.run(as_dict=True)

		rfp_totals_map = {
			d.request_for_material_item: d.total_rfp_qty
			for d in rfp_item_totals if d.request_for_material_item
		}

		rfm_doc = frappe.get_doc("Request for Material", rfm_name)

		for rfm_item in rfm_doc.items:
			total_ordered_qty = rfp_totals_map.get(rfm_item.name, 0)
			pending_qty = rfm_item.stock_qty - total_ordered_qty

			if (rfm_item.custom_rfp_quantity != total_ordered_qty or rfm_item.custom_pending_quantity != pending_qty):
				frappe.db.set_value("Request for Material Item", rfm_item.name, {
					"custom_rfp_quantity": total_ordered_qty,
					"custom_pending_quantity": pending_qty
				}, update_modified=False)

	def update_purchase_order(self, item_qty_dict):
		"""
		Update all draft Purchase Orders linked to this RFP so that:
		- Quantities are reduced as per item_qty_dict (never increased)
		- If a PO has no items left, it is deleted
		- Items in the dict not present in any PO are ignored (never added)
		"""
		if not item_qty_dict:
			return
		draft_pos = frappe.get_all(
			"Purchase Order",
			filters={
				"one_fm_request_for_purchase": self.name,
				"docstatus": 0
			},
			fields=["name"]
		)
		
		item_po_map = {}
		po_docs = {}
		for po_row in draft_pos:
			po = frappe.get_doc("Purchase Order", po_row.name)
			po_docs[po.name] = po
			for item in list(po.items):
				# Remove items not in the dict
				if item.item_code not in item_qty_dict:
					po.items.remove(item)
					continue
				if item.item_code not in item_po_map:
					item_po_map[item.item_code] = []
				item_po_map[item.item_code].append((po, item))
		# For each item_code in the dict, reduce qty across POs (never increase, never add new rows)
		for item_code, new_total_qty in item_qty_dict.items():
			ordered_quantity = self.get_ordered_qty_for_item(item_code)
			new_total_qty = max(0, new_total_qty - ordered_quantity)
			po_items = item_po_map.get(item_code, [])
			po_items.sort(key=lambda x: x[0].name)
			current_total = sum(i.qty for _, i in po_items)
			# Only reduce if needed
			if new_total_qty < current_total:
				qty_left = new_total_qty
				for po, item in po_items:
					if qty_left <= 0:
						po.items.remove(item)
					elif item.qty > qty_left:
						item.qty = qty_left
						qty_left = 0
					else:
						qty_left -= item.qty
			# If new_total_qty >= current_total, do nothing (never increase or add)
		# Remove any POs with no items
		for po in po_docs.values():
			if not po.items:
				po.delete()
			else:
				po.save(ignore_permissions=True)
		
		# Fetch all valid purchase orders linked to this Request for Purchase
		
		
	def get_ordered_qty_for_item(self, item_code):
		# Calculate the total ordered quantity for the given item_code across all submitted POs
		ordered_qty = frappe.db.get_value(
			"Purchase Order Item",
			{
				"item_code": item_code,
				"parent": ["in", [po for po in frappe.db.get_list("Purchase Order", {"one_fm_request_for_purchase": self.name, "docstatus": 1}, pluck="name")]]
			},
			"sum(qty)"
		) or 0
		return ordered_qty


	def set_exchange_rate(self):
		if not self.currency or self.currency == self.company_currency:
			self.exchange_rate = 1.0
			return

		if not self.exchange_rate or self.exchange_rate == 0:
			exchange_rate = get_exchange_rate(self.currency, self.company_currency, self.transaction_date or today())
			if exchange_rate:
				self.exchange_rate = exchange_rate

	def calculate_item_values(self):
		exchange_rate = flt(self.exchange_rate) or 1

		for item in self.items_to_order:
			if item.rate and item.qty:
				item.amount = flt(item.rate) * flt(item.qty)

				item.base_rate = flt(item.rate) * (exchange_rate)
				item.base_amount = item.qty * item.base_rate


	def calculate_totals(self):
		self.total = 0
		self.base_total = 0

		for item in self.items_to_order:
			self.total += flt(item.amount)
			self.base_total += flt(item.base_amount)

	def calculate_stock_quantities(self):
		for item in self.items_to_order:
			if item.uom and item.stock_uom:
				conversion_factor = item.conversion_factor or 1
				item.stock_qty = (item.qty or 0) * conversion_factor

	def calculate_stock_rates(self):
		for item in self.items_to_order:
			if item.uom and item.stock_uom and item.uom != item.stock_uom:
				conversion_factor = item.conversion_factor or 1
				if conversion_factor > 0:
					item.stock_rate = (item.rate or 0) / conversion_factor
			else:
				item.stock_rate = item.rate or 0

	@frappe.whitelist()
	def update_rfp_items(self, updated_items, reason):
		updated_item_names = {}
		removed_item_names = {}
		

		updated_items_data = json.loads(updated_items)
		updated_items_map = {item['name']: item for item in updated_items_data}

		# Validation and Update Phase
		items_to_remove = []
		for item in self.items_to_order:
			if item.name in updated_items_map:
				new_qty = frappe.utils.flt(updated_items_map[item.name]['qty'])

				

				ordered_qty = self.get_ordered_qty_for_item(item.item_code)
				if new_qty < ordered_qty:
					frappe.throw(_("New quantity for item {0} cannot be less than the already ordered quantity ({1}).").format(item.item_code, ordered_qty))

				# item.db_set('qty',new_qty)
				item.qty = new_qty
				updated_item_names[item.item_code] = new_qty
				#Update the same quantity in the main items table
				for main_item in self.items:
					if main_item.item_code == item.item_code:
						# main_item.db_set('qty',new_qty)
						main_item.qty = new_qty
						break
			else:
				# Item is being removed
				ordered_qty = self.get_ordered_qty_for_item(item.item_code)
				if ordered_qty > 0:
					frappe.throw(_("Cannot remove item {0} as it has already been ordered.").format(item.item_code))
				items_to_remove.append(item)
				removed_item_names[item.item_code] = item.qty

		for item in items_to_remove:
			self.remove(item)
			# Also remove from main items table
			for main_item in self.items:
				if main_item.item_code == item.item_code:
					self.remove(main_item)
					break

		# Propagate changes to draft POs
		#return the names and quantity of the updated and removed items as a string
		
		reason = "Reason for Item Update: " + reason
		self.add_comment("Comment", reason)
		self.save()
		version = frappe.new_doc("Version")
		if version.update_version_info(self.get_doc_before_save(), self):
			version.insert(ignore_permissions=True)
		self.update_purchase_order(updated_item_names)
		
		frappe.msgprint(_("Request for Purchase updated successfully."))

	def before_save(self):
		# Ensure latest exchange rate before saving (only at before_save)
		self.get_and_set_latest_exchange_rate()
		self.update_all_stock_quantities()

	def get_and_set_latest_exchange_rate(self):
		"""Fetch latest (by date desc then creation desc) Currency Exchange and overwrite exchange_rate.
		Rules:
		- If company_currency == currency => exchange_rate = 1
		- Else query Currency Exchange where date <= today
		- If record found overwrite; if none found keep existing
		- On error log and keep existing
		"""
		try:
			from_currency = getattr(self, 'company_currency', None)
			to_currency = getattr(self, 'currency', None)
			if not from_currency or not to_currency:
				return
			if from_currency == to_currency:
				self.exchange_rate = 1
				return
			latest = frappe.get_list(
				'Currency Exchange',
				filters={
					'from_currency': to_currency,
					'to_currency': from_currency,
					'date': ['<=', frappe.utils.today()]
				},
				fields=['name', 'exchange_rate', 'date', 'creation'],
				order_by='date desc, creation desc',
				page_length=1
			)
			if latest:
				rate = latest[0].get('exchange_rate')
				if rate:  # guaranteed non-zero/non-negative by business rules
					self.exchange_rate = rate
		except Exception as e:
			frappe.log_error(message=f"Exchange rate fetch failed for RFP {getattr(self, 'name', 'NEW')}: {e}", title='RFP Exchange Rate Fetch')

	def validate_conversion_factors(self):
		for item in self.items_to_order:
			if item.uom and item.stock_uom and item.uom != item.stock_uom:
				if not item.conversion_factor or item.conversion_factor == 0:
					frappe.throw(
						_("Row #{0}: Conversion factor is required when UOM ({1}) is different from Stock UOM ({2})").format(
							item.idx, item.uom, item.stock_uom
						)
					)
				
				if item.conversion_factor < 0:
					frappe.throw(
						_("Row #{0}: Conversion factor cannot be negative").format(item.idx)
					)
			
			self.update_stock_qty(item)


	def update_all_stock_quantities(self):
		for item in self.items_to_order:
			self.update_stock_qty(item)

	def update_stock_qty(self, item_row):
		conversion_factor = item_row.conversion_factor or 1
		qty = item_row.qty or 0
		
		item_row.stock_qty = qty * conversion_factor

	def set_item_defaults(self, item_row):
		if item_row.item_code and not item_row.stock_uom:
			item_doc = frappe.get_cached_doc("Item", item_row.item_code)
			item_row.stock_uom = item_doc.stock_uom
			
			if not item_row.uom:
				item_row.uom = item_doc.stock_uom
				item_row.conversion_factor = 1
			else:
				self.fetch_conversion_factor(item_row)

	def fetch_conversion_factor(self, item_row):
		if not item_row.uom or not item_row.stock_uom:
			return
		
		if item_row.uom == item_row.stock_uom:
			item_row.conversion_factor = 1
			self.update_stock_qty(item_row)
			return
		
		self.fetch_from_uom_conversion(item_row, item_row.stock_uom, item_row.uom)

	def fetch_from_uom_conversion(self, item_row, from_uom, to_uom):
		conversion = frappe.db.get_value(
			"UOM Conversion Factor",
			{
				"from_uom": to_uom,
				"to_uom": from_uom
			},
			"value"
		)
		
		if conversion:
			item_row.conversion_factor = conversion
		else:
			conversion = frappe.db.get_value(
				"UOM Conversion Factor",
				{
					"from_uom": from_uom,
					"to_uom": to_uom
				},
				"value"
			)
			
			if conversion:
				item_row.conversion_factor = 1 / conversion
			else:
				item_row.conversion_factor = 1
				frappe.msgprint(
					_("No conversion factor found between {0} and {1}. Please enter the conversion factor manually.").format(
						from_uom, to_uom
					),
					title=_("Conversion Factor Not Found"),
					indicator="orange"
				)
		
		self.update_stock_qty(item_row)


@frappe.whitelist()
def get_exchange_rate(from_currency, to_currency, transaction_date):
    filters = {
        "from_currency": to_currency,
        "to_currency": from_currency,
        "date": ("<=", transaction_date)
    }
    
    exchange_rate_doc = frappe.get_all(
        "Currency Exchange",
        filters=filters,
        fields=["exchange_rate"],
        order_by="date desc",
        limit=1
    )
    
    if exchange_rate_doc:
        return flt(exchange_rate_doc[0].exchange_rate)
    
    return None



def update_rfp_status(rfp_name):
	"""
	Updates the status of a Request for Purchase (RFP) based on the
	quantities of items ordered in linked Purchase Orders (POs).

	Args:
		rfp_name (str): The name of the Request for Purchase document.
	"""
	rfp = frappe.get_doc("Request for Purchase", rfp_name)

	# Only update the status if the RFP is in an approved state
	if rfp.workflow_state != "Approved":
		return

	# Calculate the total quantity required by the RFP
	total_required_qty = sum(item.qty for item in rfp.items)

	# Calculate the total quantity ordered across all submitted POs
	Item = frappe.qb.DocType("Purchase Order Item")
	Order = frappe.qb.DocType("Purchase Order")
	ordered_qty = (
		frappe.qb.from_(Item)
		.inner_join(Order).on(Item.parent == Order.name)
		.select(Sum(Item.qty))
		.where(Order.one_fm_request_for_purchase == rfp_name)
		.where(Order.docstatus == 1)
	).run()[0][0] or 0

	# Determine the new status based on the quantities
	new_status = None
	if ordered_qty == 0:
		new_status = "To Order"
	elif ordered_qty < total_required_qty:
		new_status = "Partially Ordered"
	else:
		new_status = "Ordered"

	# Update the RFP status if it has changed
	if rfp.status != new_status:
		rfp.db_set("status", new_status)
		frappe.db.commit()


def create_notification_log(subject, message, for_users, reference_doc):
	if 'Administrator' in for_users:
		for_users.remove('Administrator')
	for user in for_users:
		doc = frappe.new_doc('Notification Log')
		doc.subject = subject
		doc.email_content = message
		doc.for_user = user
		doc.document_type = reference_doc.doctype
		doc.document_name = reference_doc.name
		doc.from_user = reference_doc.modified_by
		# If notification log type is Alert then it will not send email for the log
		doc.type = 'Alert'
		doc.insert(ignore_permissions=True)

@frappe.whitelist()
def make_request_for_quotation(source_name, target_doc=None):
	doclist = get_mapped_doc("Request for Purchase", source_name, 	{
		"Request for Purchase": {
			"doctype": "Request for Supplier Quotation",
			"field_map": [
				["name", "request_for_purchase"]
			],
			"validation": {
				"docstatus": ["=", 1]
			}
		},
		"Request for Purchase Item": {
			"doctype": "Request for Supplier Quotation Item",
			"field_map": [
				["uom", "uom"]
			]
		}
	}, target_doc)

	return doclist

@frappe.whitelist()
def make_quotation_comparison_sheet(source_name, target_doc=None):
	doclist = get_mapped_doc("Request for Purchase", source_name, 	{
		"Request for Purchase": {
			"doctype": "Quotation Comparison Sheet",
			"field_map": [
				["name", "request_for_purchase"]
			],
			"validation": {
				"docstatus": ["=", 1]
			}
		}
	}, target_doc)
	rfq = frappe.db.get_value('Request for Supplier Quotation', {'request_for_purchase': doclist.request_for_purchase}, 'name')
	doclist.request_for_quotation = rfq if rfq else ''
	return doclist



def create_purchase_order(**args):
	args = frappe._dict(args)
	
	items_to_process = args.get('items_list', [args])
	valid_items = []
	
	for item_args in items_to_process:
		item_args = frappe._dict(item_args)
		
		rfp_item = frappe.db.get_value(
			"Request for Purchase Quotation Item",
			{
				"parent": args.request_for_purchase,
				"item_code": item_args.item_code
			},
			[
				"qty", "ordered_qty", "pending_qty", "stock_qty", 
				"stock_uom", "conversion_factor", "stock_rate",
				"is_refundable", "margin_known", "margin_type", "margin_rate_or_amount"
			],
			as_dict=True
		)
		
		if not rfp_item:
			frappe.msgprint(f"Item {item_args.item_code} not found in Request for Purchase {args.request_for_purchase}")
			continue
		
		available_qty = rfp_item.pending_qty or (rfp_item.qty - (rfp_item.ordered_qty or 0))
		
		if available_qty <= 0:
			frappe.msgprint(f"No pending quantity available for item {item_args.item_code}. All quantities have been ordered.")
			continue
		
		po_qty = min(item_args.qty, available_qty)
		
		if po_qty <= 0:
			frappe.msgprint(f"Calculated quantity is zero for item {item_args.item_code}. Skipping.")
			continue
		
		if po_qty != item_args.qty:
			frappe.msgprint(f"Requested quantity {item_args.qty} reduced to available pending quantity {po_qty} for item {item_args.item_code}")
		
		conversion_factor = item_args.get("conversion_factor") or rfp_item.conversion_factor or 1
		stock_uom = item_args.get("stock_uom") or rfp_item.stock_uom
		stock_qty = po_qty * conversion_factor
		stock_rate = item_args.get("stock_rate") or rfp_item.stock_rate or (item_args.rate / conversion_factor if conversion_factor > 0 else item_args.rate)
		
		
		is_refundable = item_args.get("is_refundable") if item_args.get("is_refundable") is not None else rfp_item.get("is_refundable", 0)
		margin_known = item_args.get("margin_known") or rfp_item.get("margin_known", '')
		margin_type = item_args.get("margin_type") or rfp_item.get("margin_type", '')
		margin_rate_or_amount = item_args.get("margin_rate_or_amount") if item_args.get("margin_rate_or_amount") is not None else rfp_item.get("margin_rate_or_amount", 0)

		
		valid_items.append({
			"item_code": item_args.item_code,
			"item_name": item_args.get("item_name") or frappe.db.get_value("Item", item_args.item_code, "item_name"),
			"description": item_args.description,
			"uom": item_args.uom,
			"stock_uom": stock_uom,
			"conversion_factor": conversion_factor,
			"qty": po_qty,
			"stock_qty": stock_qty,
			"rate": item_args.rate,
			"stock_uom_rate": stock_rate,
			"amount": po_qty * item_args.rate,
			"schedule_date": getdate(item_args.delivery_date) if (item_args.delivery_date and getdate(nowdate()) < getdate(item_args.delivery_date)) else getdate(nowdate()),
			"expected_delivery_date": item_args.delivery_date,
			"is_refundable": is_refundable,
			"margin_known": margin_known,
			"margin_type": margin_type,
			"margin_rate_or_amount": margin_rate_or_amount
		})
	
	if not valid_items:
		return None
	
	po = frappe.new_doc("Purchase Order")
	po.transaction_date = nowdate()
	po.buying_price_list = args.get('rfp_doc').price_list
	po.currency = args.get('rfp_doc').currency
	po.conversion_rate = args.get('rfp_doc').exchange_rate
	po.set_warehouse = args.warehouse
	po.quotation = args.quotation
	po.supplier = args.supplier
	po.is_subcontracted = args.is_subcontracted or "No"
	po.supplier_warehouse = args.supplier_warehouse or None
	po.one_fm_request_for_purchase = args.request_for_purchase
	po.request_for_material = frappe.db.get_value(
		"Request for Purchase",
		args.request_for_purchase,
		"request_for_material"
	)
	po.is_subcontracted = False
	po.project = args.get("rfp_doc").project
	po.is_refundable = args.get("rfp_doc").is_refundable
	po.custom_customer = args.get("rfp_doc").customer
	po.custom_site = args.get("rfp_doc").site
	po.custom_margin_rate_or_amount = args.get("rfp_doc").margin_rate_or_amount
	po.custom_margin_type = args.get("rfp_doc").margin_type

	for item in valid_items:
		po.append("items", item)
	
	if not args.do_not_save:
		po.save(ignore_permissions=True)
	
	return po



@frappe.whitelist()
def get_rfm_item_uom_data(rfm_item_names):
	if isinstance(rfm_item_names, str):
		rfm_item_names = json.loads(rfm_item_names)
	
	if not rfm_item_names:
		return []
	
	rfm_items = frappe.get_all(
		"Request for Material Item",
		filters={
			"name": ["in", rfm_item_names]
		},
		fields=[
			"name", 
			"uom", 
			"stock_uom", 
			"conversion_factor", 
			"stock_qty",
			"is_refundable",
			"margin_known",
			"margin_type",
			"margin_rate_or_amount"
		],
		ignore_permissions=True
	)
	
	return rfm_items

@frappe.whitelist()
def get_last_purchase_details(item_codes: str | list):
	# the form has already cleared its table when it asks, so answer with no hints instead of refusing
	if not frappe.has_permission("Purchase Order", "read"):
		return {}
	if isinstance(item_codes, str):
		item_codes = json.loads(item_codes)

	if not item_codes:
		return {}

	Item = frappe.qb.DocType("Purchase Order Item")
	Order = frappe.qb.DocType("Purchase Order")
	last_purchase_details = {}

	for item_code in item_codes:
		result = (
			frappe.qb.from_(Item)
			.inner_join(Order).on(Item.parent == Order.name)
			.select(Order.supplier, Item.rate)
			.where(Item.item_code == item_code)
			.where(Order.docstatus == 1)
			.orderby(Order.transaction_date, order=frappe.qb.desc)
			.limit(1)
		).run(as_dict=True)

		if result:
			last_purchase_details[item_code] = {
				'supplier': result[0].supplier,
				'rate': result[0].rate
			}

	return last_purchase_details