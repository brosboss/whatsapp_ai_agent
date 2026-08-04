# Copyright (c) 2026, WhatsApp AI Agent and contributors
# For license information, please see license.txt

import frappe
import requests

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
GRAPH_API_VERSION = "v22.0"
REQUEST_TIMEOUT = 30


def process_whatsapp_payload(payload):
	"""Processes incoming Meta webhook payload asynchronously."""
	try:
		entry = (payload.get("entry") or [None])[0]
		if not entry:
			return

		changes = (entry.get("changes") or [None])[0]
		if not changes:
			return

		value = changes.get("value") or {}
		messages = value.get("messages") or []
		if not messages:
			return  # Ignore delivery/read receipt statuses

		msg_data = messages[0]
		whatsapp_msg_id = msg_data.get("id")

		if whatsapp_msg_id and frappe.db.exists("WhatsApp Message", {"whatsapp_msg_id": whatsapp_msg_id}):
			return

		sender_phone = msg_data.get("from")
		if not sender_phone:
			return

		text_body = (msg_data.get("text") or {}).get("body") or ""
		if not text_body:
			# Text-only v1 — ignore media/interactive without body
			return

		contacts = value.get("contacts") or []
		sender_name = "Unknown"
		if contacts:
			sender_name = (contacts[0].get("profile") or {}).get("name") or "Unknown"

		conv_name = get_or_create_conversation(sender_phone, sender_name, text_body)

		msg_doc = frappe.get_doc(
			{
				"doctype": "WhatsApp Message",
				"conversation": conv_name,
				"role": "user",
				"content": text_body,
				"whatsapp_msg_id": whatsapp_msg_id,
				"sender_type": "User",
			}
		).insert(ignore_permissions=True)

		mode = frappe.db.get_value("WhatsApp Conversation", conv_name, "mode") or "Agent"
		if mode == "Human":
			current_unread = frappe.db.get_value("WhatsApp Conversation", conv_name, "unread_count") or 0
			frappe.db.set_value(
				"WhatsApp Conversation",
				conv_name,
				"unread_count",
				int(current_unread) + 1,
				update_modified=False,
			)

		frappe.db.commit()
		publish_realtime_msg(conv_name, msg_doc)

		if mode == "Agent":
			generate_ai_response(conv_name, sender_phone)
	except Exception:
		frappe.log_error(title="WhatsApp Payload Processing Error", message=frappe.get_traceback())


def get_or_create_conversation(phone, sender_name, preview_text):
	preview = (preview_text or "")[:140]
	now = frappe.utils.now_datetime()

	if not frappe.db.exists("WhatsApp Conversation", phone):
		conv = frappe.get_doc(
			{
				"doctype": "WhatsApp Conversation",
				"phone": phone,
				"sender_name": sender_name,
				"mode": "Agent",
				"unread_count": 0,
				"last_message_time": now,
				"last_message_preview": preview,
			}
		).insert(ignore_permissions=True)
		return conv.name

	frappe.db.set_value(
		"WhatsApp Conversation",
		phone,
		{
			"sender_name": sender_name or frappe.db.get_value("WhatsApp Conversation", phone, "sender_name"),
			"last_message_time": now,
			"last_message_preview": preview,
		},
	)
	return phone


def generate_ai_response(conv_name, to_phone):
	try:
		from whatsapp_ai_agent.services import atelier_bridge, escalation, intent, prompt_builder

		settings = frappe.get_single("WhatsApp Settings")
		api_key = settings.get_password("openrouter_api_key")
		if not api_key:
			frappe.log_error(title="WhatsApp AI Error", message="OpenRouter API key is not configured")
			return

		model = settings.ai_model or "openai/gpt-4o-mini"

		history = frappe.get_all(
			"WhatsApp Message",
			filters={"conversation": conv_name},
			fields=["role", "content"],
			order_by="creation desc",
			limit=10,
		)
		history.reverse()
		latest_user = ""
		for h in reversed(history):
			if h.role == "user" and h.content:
				latest_user = h.content
				break

		catalog = atelier_bridge.list_catalog_items()
		classified = intent.classify_intent(
			latest_user, catalog_items=catalog, api_key=api_key, model=model
		)

		if classified.get("escalate"):
			escalation.escalate_to_human(
				conv_name=conv_name,
				phone=to_phone,
				reason=classified.get("escalate_reason") or "Low Confidence",
				trigger_message=latest_user,
			)
			handoff = (
				"Thank you for your message. I'm connecting you with a member of our atelier team "
				"who will assist you shortly."
			)
			_store_and_send_assistant(conv_name, to_phone, handoff)
			return

		capacity_quote = None
		category = classified.get("category") or "Greeting/Closing"
		if category in ("Pricing Inquiry", "Delivery Timeline"):
			items_for_quote = classified.get("catalog_items") or []
			if not items_for_quote and catalog:
				# Default to first catalog item when customer asks generically
				items_for_quote = [{"item": catalog[0].get("name"), "qty": 1}]
			if items_for_quote:
				capacity_quote = atelier_bridge.quote_earliest_delivery(items_for_quote)

		summary = frappe.db.get_value("WhatsApp Conversation", conv_name, "conversation_summary")
		system_prompt = prompt_builder.build_system_prompt(
			category=category,
			capacity_quote=capacity_quote,
			catalog_items=catalog if category in ("Pricing Inquiry", "Delivery Timeline") else None,
			conversation_summary=summary,
		)

		messages = [{"role": "system", "content": system_prompt}]
		for h in history:
			if h.role in ("user", "assistant", "system") and h.content:
				messages.append({"role": h.role, "content": h.content})

		res = requests.post(
			OPENROUTER_URL,
			headers={
				"Authorization": f"Bearer {api_key}",
				"Content-Type": "application/json",
			},
			json={"model": model, "messages": messages},
			timeout=REQUEST_TIMEOUT,
		)
		if res.status_code != 200:
			frappe.log_error(
				title="OpenRouter API Error",
				message=f"Status {res.status_code}: {res.text[:2000]}",
			)
			return

		data = res.json()
		ai_reply = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
		if not ai_reply:
			frappe.log_error(title="OpenRouter Empty Reply", message=str(data)[:2000])
			return

		ai_reply = prompt_builder.strip_banned_phrases(ai_reply)
		_store_and_send_assistant(conv_name, to_phone, ai_reply, user_text=latest_user)
	except Exception:
		frappe.log_error(title="WhatsApp AI Generation Error", message=frappe.get_traceback())


def _store_and_send_assistant(conv_name, to_phone, ai_reply, user_text=None):
	send_result = send_whatsapp_message(to_phone, ai_reply)
	wa_msg_id = None
	if isinstance(send_result, dict):
		messages_out = send_result.get("messages") or []
		if messages_out:
			wa_msg_id = messages_out[0].get("id")

	ai_msg_payload = {
		"doctype": "WhatsApp Message",
		"conversation": conv_name,
		"role": "assistant",
		"content": ai_reply,
		"sender_type": "AI",
	}
	if wa_msg_id:
		ai_msg_payload["whatsapp_msg_id"] = wa_msg_id

	ai_msg = frappe.get_doc(ai_msg_payload).insert(ignore_permissions=True)

	# Rolling two-line conversation summary
	summary_bits = []
	if user_text:
		summary_bits.append(f"Customer: {(user_text or '')[:120]}")
	summary_bits.append(f"Agent: {(ai_reply or '')[:120]}")
	new_summary = " ".join(summary_bits)

	frappe.db.set_value(
		"WhatsApp Conversation",
		conv_name,
		{
			"last_message_time": frappe.utils.now_datetime(),
			"last_message_preview": ai_reply[:140],
			"conversation_summary": new_summary[:1000],
		},
	)
	frappe.db.commit()
	publish_realtime_msg(conv_name, ai_msg)


def _digits_only(value):
	return "".join(ch for ch in str(value or "") if ch.isdigit())


def send_whatsapp_message(to_phone, body_text):
	"""Send a text message via Meta WhatsApp Cloud API. Returns response JSON or None."""
	settings = frappe.get_single("WhatsApp Settings")
	phone_id = (settings.phone_number_id or "").strip()
	access_token = settings.get_password("access_token")

	if not phone_id or not access_token:
		frappe.log_error(
			title="WhatsApp Send Error",
			message="phone_number_id or access_token missing in WhatsApp Settings",
		)
		return None

	to_phone = _digits_only(to_phone)
	if not to_phone:
		frappe.throw("Recipient phone number is missing or invalid")

	# Block send-to-self (common after migrating sandbox recipient → production business line)
	business_digits = _get_business_phone_digits(phone_id, access_token)
	if business_digits and to_phone == business_digits:
		frappe.throw(
			"Cannot send WhatsApp messages to your own business number. "
			"Open a customer conversation (e.g. a different phone) instead."
		)

	url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{phone_id}/messages"
	headers = {
		"Authorization": f"Bearer {access_token}",
		"Content-Type": "application/json",
	}
	payload = {
		"messaging_product": "whatsapp",
		"to": to_phone,
		"type": "text",
		"text": {"body": body_text},
	}

	try:
		res = requests.post(url, headers=headers, json=payload, timeout=REQUEST_TIMEOUT)
		data = res.json() if res.content else {}
		if res.status_code >= 400:
			frappe.log_error(
				title="WhatsApp Graph API Error",
				message=f"Status {res.status_code}: {str(data)[:2000]}",
			)
		return data
	except Exception:
		frappe.log_error(title="WhatsApp Graph API Exception", message=frappe.get_traceback())
		return None


def _get_business_phone_digits(phone_id, access_token):
	"""Return digits of the registered WhatsApp business display number, cached briefly."""
	cache_key = f"whatsapp_ai_agent:business_digits:{phone_id}"
	cached = frappe.cache().get_value(cache_key)
	if cached:
		return cached

	try:
		res = requests.get(
			f"https://graph.facebook.com/{GRAPH_API_VERSION}/{phone_id}",
			headers={"Authorization": f"Bearer {access_token}"},
			params={"fields": "display_phone_number"},
			timeout=REQUEST_TIMEOUT,
		)
		if res.status_code == 200:
			digits = _digits_only((res.json() or {}).get("display_phone_number"))
			if digits:
				frappe.cache().set_value(cache_key, digits, expires_in_sec=3600)
				return digits
	except Exception:
		frappe.log_error(title="WhatsApp Business Number Lookup Error", message=frappe.get_traceback())

	return None


def publish_realtime_msg(conv_name, msg_doc):
	frappe.publish_realtime(
		event="whatsapp_new_message",
		message={
			"conversation": conv_name,
			"name": msg_doc.name,
			"role": msg_doc.role,
			"content": msg_doc.content,
			"sender_type": msg_doc.sender_type,
			"creation": str(msg_doc.creation),
			"mode": frappe.db.get_value("WhatsApp Conversation", conv_name, "mode"),
			"unread_count": frappe.db.get_value("WhatsApp Conversation", conv_name, "unread_count") or 0,
			"last_message_preview": (msg_doc.content or "")[:140],
			"sender_name": frappe.db.get_value("WhatsApp Conversation", conv_name, "sender_name"),
			"phone": frappe.db.get_value("WhatsApp Conversation", conv_name, "phone"),
		},
		after_commit=True,
	)
