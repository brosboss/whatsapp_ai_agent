# Copyright (c) 2026, WhatsApp AI Agent and contributors
# For license information, please see license.txt

"""Human-mode escalation: flip conversation, log, notify owner."""

from __future__ import annotations

import frappe


def _two_sentence_summary(phone: str, trigger: str, existing_summary: str | None = None) -> str:
	preview = (trigger or "").strip()
	if len(preview) > 180:
		preview = preview[:177] + "..."
	base = (existing_summary or "").strip()
	if base:
		return f"{base} Customer just said: \"{preview}\". Escalating to a human agent now."
	return (
		f"Customer on WhatsApp ({phone}) needs human help. "
		f"Their latest message: \"{preview}\"."
	)


def escalate_to_human(
	conv_name: str,
	phone: str,
	reason: str,
	trigger_message: str,
	context_summary: str | None = None,
) -> str:
	"""Set conversation to Human, create Escalation Log, notify owner. Returns log name."""
	existing = frappe.db.get_value("WhatsApp Conversation", conv_name, "conversation_summary")
	summary = context_summary or _two_sentence_summary(phone, trigger_message, existing)

	frappe.db.set_value(
		"WhatsApp Conversation",
		conv_name,
		{
			"mode": "Human",
			"conversation_summary": summary[:1000],
		},
	)

	# Bump unread so Desk shows attention needed
	current_unread = frappe.db.get_value("WhatsApp Conversation", conv_name, "unread_count") or 0
	frappe.db.set_value(
		"WhatsApp Conversation",
		conv_name,
		"unread_count",
		int(current_unread) + 1,
		update_modified=False,
	)

	log = frappe.get_doc(
		{
			"doctype": "WhatsApp Escalation Log",
			"phone_number": phone,
			"conversation": conv_name,
			"reason": reason or "Low Confidence",
			"trigger_message": trigger_message,
			"context_summary": summary,
			"status": "Open",
		}
	).insert(ignore_permissions=True)

	_notify_owner(phone, reason, summary)
	frappe.db.commit()
	return log.name


def _notify_owner(customer_phone: str, reason: str, summary: str):
	settings = frappe.get_single("WhatsApp Settings")
	owner = (settings.owner_notify_phone or "").strip()
	if not owner:
		frappe.logger("whatsapp_ai_agent").info(
			"Escalation created but owner_notify_phone is empty; skipping owner WhatsApp alert"
		)
		return

	body = (
		f"PRIORITY escalation\n"
		f"From: {customer_phone}\n"
		f"Reason: {reason}\n"
		f"{summary}"
	)
	try:
		from whatsapp_ai_agent.api.tasks import send_whatsapp_message

		send_whatsapp_message(owner, body[:1500])
	except Exception:
		frappe.log_error(title="Owner Escalation Notify Error", message=frappe.get_traceback())
