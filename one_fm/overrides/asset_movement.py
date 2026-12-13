from __future__ import unicode_literals
from frappe.model.document import Document

class AssetMovement(Document):
    """Subclasses Document, not the ERPNext controller, so the ERPNext Asset Movement checks stay off.

    The lifecycle and the cancellation run in the Asset Movement Processa maps and their Server Scripts.
    """
