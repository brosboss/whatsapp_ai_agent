# Copyright (c) 2026, WhatsApp AI Agent and contributors
# For license information, please see license.txt

import frappe

from whatsapp_ai_agent.api.tasks import publish_realtime_msg, send_whatsapp_message


@frappe.whitelist()
def get_conversations(limit=50):
	"""Return conversations sorted by last_message_time for the Desk chat UI."""
	limit = min(int(limit or 50), 200)
	return frappe.get_all(
		"WhatsApp Conversation",
		fields=[
			"name",
			"phone",
			"sender_name",
			"mode",
			"unread_count",
			"last_message_time",
			"last_message_preview",
		],
		order_by="last_message_time desc",
		limit_page_length=limit,
	)


@frappe.whitelist()
def get_messages(conversation, limit=100):
	"""Return messages for a conversation (oldest first)."""
	if not conversation:
		frappe.throw("conversation is required")

	limit = min(int(limit or 100), 500)
	rows = frappe.get_all(
		"WhatsApp Message",
		filters={"conversation": conversation},
		fields=["name", "role", "content", "sender_type", "creation", "whatsapp_msg_id"],
		order_by="creation desc",
		limit_page_length=limit,
	)
	rows.reverse()
	return rows


@frappe.whitelist()
def set_conversation_mode(conversation, mode):
	"""Flip conversation between Agent and Human modes."""
	if not conversation:
		frappe.throw("conversation is required")
	if mode not in ("Agent", "Human"):
		frappe.throw("mode must be Agent or Human")

	if not frappe.db.exists("WhatsApp Conversation", conversation):
		frappe.throw("Conversation not found", frappe.DoesNotExistError)

	values = {"mode": mode}
	if mode == "Human":
		# Opening for human ops — keep unread until messages are loaded/cleared
		pass
	frappe.db.set_value("WhatsApp Conversation", conversation, values)
	frappe.db.commit()
	return {"conversation": conversation, "mode": mode}


@frappe.whitelist()
def mark_conversation_read(conversation):
	"""Clear unread badge when an operator opens a conversation."""
	if not conversation:
		frappe.throw("conversation is required")
	if not frappe.db.exists("WhatsApp Conversation", conversation):
		frappe.throw("Conversation not found", frappe.DoesNotExistError)

	frappe.db.set_value("WhatsApp Conversation", conversation, "unread_count", 0)
	frappe.db.commit()
	return {"conversation": conversation, "unread_count": 0}


@frappe.whitelist()
def send_human_message(conversation, content):
	"""Send a manual operator reply via Meta and store it in WhatsApp Message."""
	if not conversation:
		frappe.throw("conversation is required")
	content = (content or "").strip()
	if not content:
		frappe.throw("Message content is required")

	conv = frappe.get_doc("WhatsApp Conversation", conversation)
	to_phone = conv.phone
	if not to_phone:
		frappe.throw("Conversation has no phone number")

	send_result = send_whatsapp_message(to_phone, content)
	wa_msg_id = None
	if isinstance(send_result, dict):
		messages_out = send_result.get("messages") or []
		if messages_out:
			wa_msg_id = messages_out[0].get("id")
		if send_result.get("error"):
			frappe.throw(f"WhatsApp send failed: {send_result.get('error')}")

	msg_payload = {
		"doctype": "WhatsApp Message",
		"conversation": conversation,
		"role": "assistant",
		"content": content,
		"sender_type": "Human Agent",
	}
	if wa_msg_id:
		msg_payload["whatsapp_msg_id"] = wa_msg_id

	msg_doc = frappe.get_doc(msg_payload).insert(ignore_permissions=True)

	frappe.db.set_value(
		"WhatsApp Conversation",
		conversation,
		{
			"last_message_time": frappe.utils.now_datetime(),
			"last_message_preview": content[:140],
			"unread_count": 0,
		},
	)
	frappe.db.commit()
	publish_realtime_msg(conversation, msg_doc)

	return {
		"name": msg_doc.name,
		"conversation": conversation,
		"role": msg_doc.role,
		"content": msg_doc.content,
		"sender_type": msg_doc.sender_type,
		"creation": str(msg_doc.creation),
	}
