"""Transit Log code the Processa scripts call or the forms use.

track_shipment asks the courier API; create_transit_log_from_po and create_transit_log_from_rfm build a log from the site rule values.
"""

import frappe
from frappe import _

from one_fm.one_fm.processa_rules import site_rules


# ---------------------------------------------------------------------------
# Courier API Tracking
# ---------------------------------------------------------------------------

def track_shipment(courier: str, tracking_number: str) -> dict:
	"""Track a shipment with the courier Supplier's API provider, using the Supplier's stored keys.

	Returns the provider reply: transit_status and expected_delivery_date, or an empty dict.
	"""
	supplier = frappe.get_cached_doc("Supplier", courier)
	provider = supplier.custom_courier_api_provider

	# Decrypt the stored keys and strip whitespace from copy-paste artifacts
	api_key = (supplier.get_password("custom_api_key") or "").strip() if supplier.custom_api_key else ""
	api_secret = (supplier.get_password("custom_api_secret") or "").strip() if supplier.custom_api_secret else ""
	account_number = (supplier.custom_api_account_number or "").strip()

	if provider == "DHL":
		return _track_dhl(tracking_number, api_key)
	if provider == "FedEx":
		return _track_fedex(tracking_number, api_key, api_secret, account_number)
	if provider == "UPS":
		return _track_ups(tracking_number, api_key, api_secret)
	return {}


# ---------------------------------------------------------------------------
# Transit Log Creation Utilities
# ---------------------------------------------------------------------------

@frappe.whitelist()
def create_transit_log_from_po(po_name: str) -> str:
	"""Create a Transit Log from a submitted Purchase Order and return its name.

	Used by the Purchase Order submit updates and the "Create Transit Log" button on the form.
	"""
	return _create_transit_log("Purchase Order", po_name)


@frappe.whitelist()
def create_transit_log_from_rfm(rfm_name: str) -> str:
	"""Create a Transit Log from a submitted Sample Stock Receipt Request for Material and return its name."""
	return _create_transit_log("Request for Material", rfm_name)


def _create_transit_log(source_doctype: str, source_name: str) -> str:
	frappe.has_permission(source_doctype, "read", throw=True)

	source = frappe.get_doc(source_doctype, source_name)
	source.check_permission("read")

	rules = site_rules("Transit Log - Fetch Reference Details")
	if rules is None:
		frappe.throw(_("The Transit Log rules are not available. Import the Transit Log process configuration."))

	values = rules["new_log_values"](source)

	transit_log = frappe.get_doc({
		"doctype": "Transit Log",
		"reference_doctype": values["reference_doctype"],
		"reference_name": values["reference_name"],
		"purpose": values["purpose"],
		"courier": values["courier"],
		"status": "Pending",
		"api_sync_status": "Not Started",
		"transit_item_details": values["items"],
	})
	transit_log.insert(ignore_permissions=True)

	frappe.msgprint(
		_("Transit Log {0} created successfully.").format(
			frappe.utils.get_link_to_form("Transit Log", transit_log.name)
		),
		alert=True,
		indicator="green"
	)

	return transit_log.name


# ---------------------------------------------------------------------------
# Courier API Clients - Placeholder Implementations
# ---------------------------------------------------------------------------

def _track_dhl(tracking_number: str, api_key: str) -> dict:
	"""DHL Shipment Tracking API integration.

	API Docs: https://developer.dhl.com/api-reference/shipment-tracking

	Returns dict with keys: transit_status, expected_delivery_date
	"""
	import requests

	if not api_key:
		frappe.log_error(
			title=_("DHL API: Missing API Key"),
			message=_("API Key is required for DHL tracking.")
		)
		return {}

	url = "https://api-eu.dhl.com/track/shipments"
	headers = {
		"DHL-API-Key": api_key
	}
	params = {
		"trackingNumber": tracking_number
	}

	try:
		response = requests.get(url, headers=headers, params=params, timeout=30)
		response.raise_for_status()

		data = response.json()
		shipments = data.get("shipments", [])
		if not shipments:
			return {}

		shipment = shipments[0]
		status_raw = shipment.get("status", {}).get("statusCode", "")
		estimated_delivery = shipment.get("estimatedTimeOfDelivery", "")

		return {
			"transit_status": status_raw,
			"expected_delivery_date": estimated_delivery[:10] if estimated_delivery else ""
		}

	except requests.exceptions.RequestException as e:
		frappe.log_error(
			title=_("DHL API Error"),
			message=str(e)
		)
		return {}


def _track_fedex(tracking_number: str, api_key: str, api_secret: str, account_number: str) -> dict:
	"""FedEx Track API integration.

	API Docs: https://developer.fedex.com/api/en-us/catalog/track/v1/docs.html

	Returns dict with keys: transit_status, expected_delivery_date
	"""
	import requests

	if not api_key or not api_secret:
		frappe.log_error(
			title=_("FedEx API: Missing Credentials"),
			message=_("API Key and API Secret are required for FedEx tracking.")
		)
		return {}

	# Step 1: Get OAuth token
	token_url = "https://apis.fedex.com/oauth/token"
	token_data = {
		"grant_type": "client_credentials",
		"client_id": api_key,
		"client_secret": api_secret
	}

	try:
		token_response = requests.post(token_url, data=token_data, timeout=30)
		token_response.raise_for_status()
		access_token = token_response.json().get("access_token", "")

		if not access_token:
			return {}

		# Step 2: Track shipment
		track_url = "https://apis.fedex.com/track/v1/trackingnumbers"
		track_headers = {
			"Authorization": "Bearer " + access_token,
			"Content-Type": "application/json",
			"X-locale": "en_US"
		}
		track_payload = {
			"trackingInfo": [
				{
					"trackingNumberInfo": {
						"trackingNumber": tracking_number
					}
				}
			],
			"includeDetailedScans": False
		}

		track_response = requests.post(track_url, headers=track_headers, json=track_payload, timeout=30)
		track_response.raise_for_status()

		track_data = track_response.json()
		results = track_data.get("output", {}).get("completeTrackResults", [])

		if not results:
			return {}

		track_result = results[0].get("trackResults", [{}])[0]
		status_raw = track_result.get("latestStatusDetail", {}).get("statusByLocale", "")
		delivery_detail = track_result.get("estimatedDeliveryTimeWindow", {})
		estimated_delivery = delivery_detail.get("window", {}).get("ends", "")

		return {
			"transit_status": status_raw,
			"expected_delivery_date": estimated_delivery[:10] if estimated_delivery else ""
		}

	except requests.exceptions.RequestException as e:
		frappe.log_error(
			title=_("FedEx API Error"),
			message=str(e)
		)
		return {}


def _track_ups(tracking_number: str, api_key: str, api_secret: str) -> dict:
	"""UPS Tracking API integration.

	API Docs: https://developer.ups.com/api/reference/tracking

	Returns dict with keys: transit_status, expected_delivery_date
	"""
	import requests

	if not api_key or not api_secret:
		frappe.log_error(
			title=_("UPS API: Missing Credentials"),
			message=_("API Key and API Secret are required for UPS tracking.")
		)
		return {}

	# Step 1: Get OAuth token
	token_url = "https://onlinetools.ups.com/security/v1/oauth/token"
	token_data = {
		"grant_type": "client_credentials"
	}

	try:
		token_response = requests.post(
			token_url,
			data=token_data,
			auth=(api_key, api_secret),
			timeout=30
		)
		token_response.raise_for_status()
		access_token = token_response.json().get("access_token", "")

		if not access_token:
			return {}

		# Step 2: Track shipment
		track_url = f"https://onlinetools.ups.com/api/track/v1/details/{tracking_number}"
		track_headers = {
			"Authorization": "Bearer " + access_token,
			"Content-Type": "application/json",
			"transId": tracking_number,
			"transactionSrc": "one_fm"
		}

		track_response = requests.get(track_url, headers=track_headers, timeout=30)
		track_response.raise_for_status()

		track_data = track_response.json()
		shipment = track_data.get("trackResponse", {}).get("shipment", [{}])[0]
		package = shipment.get("package", [{}])[0]

		status_raw = package.get("currentStatus", {}).get("description", "")
		delivery_date_info = package.get("deliveryDate", [{}])
		estimated_delivery = ""
		if delivery_date_info:
			estimated_delivery = delivery_date_info[0].get("date", "")

		return {
			"transit_status": status_raw,
			"expected_delivery_date": estimated_delivery[:10] if estimated_delivery else ""
		}

	except requests.exceptions.RequestException as e:
		frappe.log_error(
			title=_("UPS API Error"),
			message=str(e)
		)
		return {}
