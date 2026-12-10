import frappe
from frappe import _
from frappe.utils import cstr


class ItemPriceDuplicateItem(frappe.ValidationError):
	pass


class ItemPriceOverride:
	def is_service_item(self):
		is_stock_item, subitem_group = frappe.get_value("Item", self.item_code, ["is_stock_item", "subitem_group"])
		return is_stock_item == 0 and subitem_group == "Service"

	def validate_from_to_dates(self, from_date, to_date):
		if not self.is_service_item():
			super().validate_from_to_dates(from_date, to_date)

	def check_duplicates(self):
		item_price = frappe.qb.DocType("Item Price")
		fields = ["uom", "valid_from", "valid_upto", "packing_unit", "customer", "supplier", "currency", "batch_no"]
		if self.is_service_item():
			fields = [field for field in fields if field not in ("valid_from", "valid_upto")]
		attributes = [field for field in ("gender", "shift_hours", "days_off") if self.get(field)]

		query = (
			frappe.qb.from_(item_price)
			.select(item_price.name)
			.where(item_price.item_code == self.item_code)
			.where(item_price.price_list == self.price_list)
			.where(item_price.name != self.name)
			.limit(1)
		)
		for field in fields + attributes:
			value = self.get(field)
			if value and cstr(value) != "0":
				query = query.where(item_price[field] == value)
			elif field in ("packing_unit", "shift_hours", "days_off"):
				query = query.where(item_price[field].isnull() | (item_price[field] == 0))
			elif field in ("valid_from", "valid_upto"):
				query = query.where(item_price[field].isnull())
			else:
				query = query.where(item_price[field].isnull() | (item_price[field] == ""))

		if query.run():
			message = _("Item Price appears multiple times based on Price List, Supplier/Customer, Currency, Item, UOM, Qty, Dates")
			labels = "".join(f", {field.replace('_', ' ').title()}" for field in attributes)
			frappe.throw(message + labels, ItemPriceDuplicateItem)
