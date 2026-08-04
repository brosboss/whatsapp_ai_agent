# Copyright (c) 2026, WhatsApp AI Agent and contributors
# For license information, please see license.txt

import json

import frappe
from werkzeug.wrappers import Response


@frappe.whitelist(allow_guest=True)
def handle_webhook():
	"""Handles GET (Meta Verification) and POST (Incoming Webhooks)."""
	if frappe.request.method == "GET":
		return verify_webhook()
	if frappe.request.method == "POST":
		return receive_message()
	frappe.throw("Method Not Allowed", frappe.PermissionError)


def verify_webhook():
	params = frappe.request.args
	mode = params.get("hub.mode")
	token = params.get("hub.verify_token")
	challenge = params.get("hub.challenge")

	verify_token = frappe.db.get_single_value("WhatsApp Settings", "verify_token")

	if mode == "subscribe" and token and verify_token and token == verify_token:
		# Meta expects the raw challenge string as plain text (not JSON)
		return Response(str(challenge or ""), mimetype="text/plain", status=200)

	frappe.throw("Forbidden: Token Mismatch", frappe.PermissionError)


def receive_message():
	try:
		raw = frappe.request.data or b"{}"
		if isinstance(raw, bytes):
			raw = raw.decode("utf-8")
		payload = json.loads(raw or "{}")

		# Immediately delegate so Meta gets a 200 OK within Meta's timeout window
		frappe.enqueue(
			"whatsapp_ai_agent.api.tasks.process_whatsapp_payload",
			queue="short",
			payload=payload,
			now=frappe.flags.in_test,
		)
		return {"status": "success"}
	except Exception:
		frappe.log_error(title="WhatsApp Webhook Error", message=frappe.get_traceback())
		return {"status": "error"}
