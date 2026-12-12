import frappe
from frappe import _

from erpnext.assets.doctype.asset.asset import Asset

# Shared Server Script that gives a cancelled Asset Movement's units back to its Request for Material.
RFM_SCRIPT = "Asset Movement - Update Request for Material"
# The function in that script that does the give-back, called as (movement, on_cancel=True).
RFM_FUNCTION = "update_request_for_material"


class AssetOverride(Asset):
    def cancel_movement_entries(self):
        """Give the Request for Material its units back before ERPNext cancels the movements.

        ERPNext cancels an Asset's submitted movements natively, which skips the Asset Movement
        Cancellation map and so the Request for Material give-back. The movements are cancelled
        by super() after the rule has run for each of them.
        """
        if frappe.flags.get("bpmn_engine_action"):
            from one_fm.one_fm.processa_rules import site_rules

            rules = site_rules(RFM_SCRIPT)
            if rules is None:
                frappe.throw(
                    _("Server Script {0} is missing. Import the Asset Movement process configuration.").format(
                        RFM_SCRIPT
                    )
                )

            for movement_name in self.get_submitted_movements():
                movement = frappe.get_doc("Asset Movement", movement_name)
                rules[RFM_FUNCTION](movement, on_cancel=True)

        super(AssetOverride, self).cancel_movement_entries()

    def get_submitted_movements(self):
        """Names of the submitted Asset Movements that move this asset."""
        names = frappe.get_all(
            "Asset Movement Item",
            filters={"asset": self.name, "docstatus": 1},
            pluck="parent",
            order_by="creation asc",
        )
        return list(dict.fromkeys(names))

    def validate(self):
        super(AssetOverride, self).validate()
        self.validate_refundable_asset()

    def validate_refundable_asset(self):
        if self.get('custom_is_refundable'):
            self.calculate_depreciation = 0
            
            if self.asset_owner != 'Customer':
                self.asset_owner = 'Customer'
            
            if not self.customer and self.purchase_receipt:
                pr_supplier = frappe.db.get_value('Purchase Receipt', self.purchase_receipt, 'supplier')
                if pr_supplier:
                    customer = frappe.db.get_value('Supplier', pr_supplier, 'represents_company')
                    if customer:
                        self.customer = customer

    def before_save(self):
        if self.get('custom_is_refundable'):
            self.calculate_depreciation = 0

    def make_depreciation_schedule(self):
        if self.get('custom_is_refundable'):
            return

        super(AssetOverride, self).make_depreciation_schedule()

    def get_depreciation_amount(self):
        if self.get('custom_is_refundable'):
            return 0
        
        return super(AssetOverride, self).get_depreciation_amount()