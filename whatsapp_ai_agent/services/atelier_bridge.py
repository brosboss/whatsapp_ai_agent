# Copyright (c) 2026, WhatsApp AI Agent and contributors
# For license information, please see license.txt

"""Dynamic bridge to atelier_flow — never import atelier_flow directly."""

from __future__ import annotations

import frappe


def is_atelier_available() -> bool:
	try:
		return "atelier_flow" in frappe.get_installed_apps()
	except Exception:
		return False


def quote_earliest_delivery(items_list):
	"""Call atelier_flow capacity engine via get_attr, or return None if unavailable."""
	if not is_atelier_available():
		return None
	try:
		fn = frappe.get_attr("atelier_flow.services.capacity.calculate_earliest_delivery_date")
		return fn(items_list or [])
	except Exception:
		frappe.log_error(
			title="Atelier Bridge Capacity Error",
			message=frappe.get_traceback(),
		)
		return None


def list_catalog_items(limit: int = 20):
	"""Return active Couture Item rows for prompt context when atelier is installed."""
	if not is_atelier_available():
		return []
	try:
		return frappe.get_all(
			"Couture Item",
			fields=["name", "item_name", "category", "base_price", "estimated_labor_hours"],
			limit=limit,
			order_by="item_name asc",
		)
	except Exception:
		return []
